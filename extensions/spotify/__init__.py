"""Extension Spotify — gestion collaborative de playlists avec système de votes.

Chaque serveur a sa playlist, tenue par le bot : on y ajoute, retire et vote des
morceaux ici, et Spotify, YouTube et Deezer en gardent chacun une copie.

The class is assembled as a mixin composition so that each concern lives in
its own module (``playlist``, ``daily``, ``proposals``, ``reminders``,
``member``, ``mirror``, ``account``). Shared data classes, constants, and
embed builders are in :mod:`._common`. OAuth re-authorization moved to the
Web UI dashboard (``src/webui/routes/spotify.py``).
"""

import asyncio
import os
from datetime import datetime
from typing import Any

from interactions import Client, Extension, listen

from features.spotify import reattribution_map, unmapped_contributors
from features.spotify.streak import with_past_votes
from features.userdata import register_forget_hook, unregister_forget_hook
from src.core import clock
from src.core import logging as logutil
from src.core.logging import log_failure

from ._common import SERVERS, ServerData, active_servers
from .account import AccountMixin
from .daily import DailyVoteMixin
from .member import MemberMixin
from .mirror import MirrorMixin
from .playlist import PlaylistMixin
from .proposals import ProposalsMixin
from .reminders import VoteRemindersMixin

logger = logutil.init_logger(__name__)


class SpotifyExtension(
    Extension,
    PlaylistMixin,
    DailyVoteMixin,
    ProposalsMixin,
    VoteRemindersMixin,
    MemberMixin,
    MirrorMixin,
    AccountMixin,
):
    """Discord extension combining playlist and vote behaviours."""

    MODULE_KEYS = ("moduleSpotify",)
    GLOBAL_SECTIONS = ("discord",)  # /nextvote is scoped to devGuildId at import

    def __init__(self, bot: Client):
        self.bot: Client = bot
        self._daily_retries: dict[str, asyncio.Task[None]] = {}

    async def async_drop(self) -> None:
        """Cancel the daily runs waiting for a retry: the next instance runs its own."""
        unregister_forget_hook("reminders")
        for task in self._daily_retries.values():
            task.cancel()
        self._daily_retries.clear()

    def get_server(self, guild_id: Any) -> ServerData:
        """Look up the per-guild state container."""
        return SERVERS[str(guild_id)]

    @listen()
    async def on_startup(self):
        # Vote reminders live in memory between saves: /mes-donnees goes through them.
        register_forget_hook("reminders", self.forget_member_reminders)
        # A guild whose state can't be read (MongoDB down) neither stops the
        # other guilds nor the tasks, which used to never start: Startup fires
        # once per process. Its state is loaded on first use instead.
        for server in active_servers():
            try:
                await self.ensure_state(server)
            except Exception as e:
                log_failure(logger, "Spotify state of guild %s not loaded: %s", server.guild_id, e)
                continue
            # Polls posted before the prefixed buttons (P48) get them, once.
            try:
                await self.upgrade_daily_vote_buttons(server)
                await self.upgrade_proposal_buttons(server)
            except Exception as e:
                log_failure(
                    logger, "Spotify vote buttons of %s not upgraded: %s", server.guild_id, e
                )
        for task in (
            self.check_playlist_changes,
            self.randomvote,
            self.reminder_check,
            self.check_for_end,
            self.new_titles_playlist,
            self.mirror_playlists,
            self.check_login,
        ):
            if not task.running:
                task.start()

    async def ensure_state(self, server: ServerData) -> None:
        """Load *server*'s daily vote, playlist snapshot and reminders once.

        Called before anything reads or rewrites them. Raises ``DatabaseError``
        while MongoDB can't be read, so a task skips the guild for this run
        rather than act on empty state (and, say, save an empty reminder list
        over the stored one).
        """
        if server.loaded:
            return
        await self.load_voteinfos(server)
        await self.load_snapshot(server)
        await self.load_reminders(server)
        server.loaded = True
        await self.fix_spotify_attributions(server)

    async def fix_spotify_attributions(self, server: ServerData):
        """Credit tracks stored under a now-mapped Spotify id to its Discord member.

        Runs at startup and after every dashboard save of the module (which
        reloads the extension), so adding someone to the Spotify → Discord
        mapping also fixes the tracks they added before.
        """
        try:
            changed = await server.repo.reattribute_added_by(
                reattribution_map(server.spotify2discord)
            )
            if changed:
                logger.info(
                    "%s titre(s)/vote(s) réattribué(s) d'un ID Spotify à un membre Discord "
                    "(serveur %s)",
                    changed,
                    server.guild_id,
                )
            unmapped = unmapped_contributors(await server.repo.added_by_counts())
            for spotify_id, count in unmapped.items():
                logger.warning(
                    "%s titre(s) attribué(s) à l'ID Spotify %r, absent du mapping "
                    "Spotify → Discord (serveur %s)",
                    count,
                    spotify_id,
                    server.guild_id,
                )
        except Exception as e:
            log_failure(
                logger,
                "Réattribution des titres impossible pour le serveur %s : %s",
                server.guild_id,
                e,
            )

    async def load_voteinfos(self, server: ServerData):
        doc = await server.repo.get_vote_infos()
        if doc:
            server.vote_infos = {k: v for k, v in doc.items() if k != "_id"}
        else:
            server.vote_infos = {}
        # Once per server; kept with the next save of the vote.
        if not server.vote_infos.get("past_votes_counted"):
            streak = with_past_votes(
                server.vote_infos, (await server.repo.find_vote_docs({})).values()
            )
            server.vote_infos.update({**streak.fields(), "past_votes_counted": True})

    async def save_voteinfos(self, server: ServerData) -> None:
        await server.repo.save_vote_infos(server.vote_infos)

    async def load_snapshot(self, server: ServerData):
        doc = await server.repo.get_snapshot()
        if doc:
            server.snapshot = {k: v for k, v in doc.items() if k != "_id"}
        else:
            server.snapshot = {"duration": 0, "length": 0}

    async def save_snapshot(self, server: ServerData) -> None:
        await server.repo.save_snapshot(server.snapshot)

    async def load_reminders(self, server: ServerData):
        server.reminders = {}
        server.stored_reminders = {}
        for doc in await server.repo.list_reminders():
            server.stored_reminders[doc["_id"]] = sorted(doc["user_ids"])
            # Stored as text on the community's wall clock.
            wall = datetime.strptime(doc["_id"], "%Y-%m-%d %H:%M:%S")
            server.reminders[wall.replace(tzinfo=clock.LOCAL_TZ)] = set(doc["user_ids"])

    async def save_reminders(self, server: ServerData) -> None:
        """Write the reminders that changed since the last save; nothing when none did."""
        async with server.reminders_lock:
            holders: dict[str, set[int]] = {}
            for remind_time, user_ids in server.reminders.items():
                at = clock.to_local(remind_time).strftime("%Y-%m-%d %H:%M:%S")
                # Two instants share a wall time the night the clocks go back.
                holders.setdefault(at, set()).update(user_ids)
            wanted = {at: sorted(ids) for at, ids in holders.items() if ids}
            stored = server.stored_reminders
            changed = {at: ids for at, ids in wanted.items() if stored.get(at) != ids}
            gone = [at for at in stored if at not in wanted]
            if not changed and not gone:
                return
            await server.repo.save_reminders(changed, gone)
            server.stored_reminders = wanted
