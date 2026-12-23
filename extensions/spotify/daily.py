"""The daily vote: keep or remove a song of the playlist, every evening at 20:00."""

import asyncio
import re
from datetime import datetime

from interactions import (
    ActionRow,
    Button,
    ButtonStyle,
    ComponentContext,
    SlashContext,
    Task,
    Timestamp,
    TimestampStyles,
    TimeTrigger,
    component_callback,
    slash_command,
)
from interactions.client.utils import timestamp_converter

from features.spotify import MIN_VOTES, should_send_low_vote_reminder
from features.spotify.songs import credit
from features.spotify.streak import VoteStreak, member_streak_line, streak_line, streak_over_line
from features.spotify.votes import (
    daily_outcome,
    pick_vote_track,
    tally_daily_votes,
)
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.errors import is_expected_failure
from src.core.logging import log_failure
from src.core.tasks import spawn
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.messages import (
    copy_embed,
    edit_message_if_changed,
    guild_id_of,
    message_of,
    send_error,
)
from src.discord_ext.scopes import guild_scopes
from src.webui.auth import configured_developer_ids

from ._base import SpotifyBase
from ._common import (
    DEV_GUILD,
    TOO_FAST,
    ServerData,
    active_servers,
    has_legacy_ids,
    is_active,
    track_of,
    vote_cooldown,
)
from ._embeds import EmbedType, add_missing_preview, embed_message_vote, embed_song

logger = logutil.init_logger(__name__)

# After an outage, a guild's daily run is tried again this many seconds after
# the previous try, once per delay, rather than the next evening.
DAILY_RETRY_DELAYS = (60, 300, 900)


def daily_vote_state(server: ServerData) -> tuple:
    """What a daily run changes: the open poll, its song, how often it was extended."""
    infos = server.vote_infos
    return (infos.get("message_id"), infos.get("track_id"), infos.get("extensions") or 0)


# The daily poll's buttons: ``spotify_vote:<choice>``, answered by one callback.
DAILY_VOTE_PREFIX = "spotify_vote"
DAILY_CHOICES = ("conserver", "supprimer", "menfou", "annuler")
DAILY_VOTE_RE = re.compile(rf"^{DAILY_VOTE_PREFIX}:({'|'.join(DAILY_CHOICES)})$")
# The bare ids of the polls posted before P48.
LEGACY_DAILY_IDS = frozenset(DAILY_CHOICES)


def daily_vote_buttons() -> list[ActionRow]:
    """Conserver, Supprimer, Menfou, Annuler."""
    look = {
        "conserver": ("Conserver", ButtonStyle.SUCCESS, "✅"),
        "supprimer": ("Supprimer", ButtonStyle.DANGER, "🗑️"),
        "menfou": ("Menfou", ButtonStyle.SECONDARY, "🤷"),
        "annuler": ("Annuler", ButtonStyle.SECONDARY, "❌"),
    }
    return [
        ActionRow(
            *(
                Button(
                    label=label,
                    style=style,
                    emoji=emoji,
                    custom_id=f"{DAILY_VOTE_PREFIX}:{choice}",
                )
                for choice, (label, style, emoji) in look.items()
            )
        )
    ]


class DailyVoteMixin(SpotifyBase):
    """The daily poll, its buttons, and /nextvote."""

    @Task.create(TimeTrigger(hour=20, minute=0, utc=False))
    async def randomvote(self):
        """Daily keep/remove poll — closes the previous one and opens the next."""
        for server in active_servers():
            with log_context.scope(guild_id=server.guild_id):
                await self._run_daily_vote(server)

    async def _run_daily_vote(self, server: ServerData) -> None:
        """One guild's daily run; after an outage, tried again later that evening.

        A connection reset from Discord or Spotify used to leave the vote of the
        day undone until the next evening (2026-11-30).
        """
        due = None
        try:
            await self.ensure_state(server)
            due = daily_vote_state(server)
            await self._randomvote_for_server(server)
        except Exception as e:
            log_failure(logger, "Error in randomvote for server %s: %s", server.guild_id, e)
            if is_expected_failure(e):
                self._schedule_daily_retry(server, due)

    def _schedule_daily_retry(self, server: ServerData, due: tuple | None) -> None:
        """Try *server*'s daily run again soon, unless a retry is already waiting."""
        pending = self._daily_retries.get(server.guild_id)
        if pending is not None and not pending.done():
            return
        self._daily_retries[server.guild_id] = spawn(
            self._retry_daily_vote(server, due),
            name=f"spotify-daily-retry-{server.guild_id}",
            log=logger,
        )

    async def _retry_daily_vote(self, server: ServerData, due: tuple | None) -> None:
        """Run the daily vote again after each delay, until it goes through.

        *due* is the vote's state when the failed run began (``None`` when it
        couldn't be read). A retry only runs while the state is still that one,
        or no vote is open (the old one closed, the next didn't open): anything
        else means the run, or a ``/nextvote`` since, got through, and running
        again would close a fresh poll or extend one twice.
        """
        for attempt, delay in enumerate(DAILY_RETRY_DELAYS, start=1):
            await asyncio.sleep(delay)
            if not is_active(server):
                return  # switched off, or its data deleted, since the run failed
            with log_context.scope(guild_id=server.guild_id):
                state = daily_vote_state(server)
                if due is not None and state != due and state[0] is not None:
                    logger.info("Vote du jour du serveur %s déjà passé", server.guild_id)
                    return
                logger.info(
                    "Vote du jour du serveur %s : nouvel essai (%s/%s)",
                    server.guild_id,
                    attempt,
                    len(DAILY_RETRY_DELAYS),
                )
                try:
                    await self.ensure_state(server)
                    if due is None:
                        due = daily_vote_state(server)
                    await self._randomvote_for_server(server)
                    return
                except Exception as e:
                    log_failure(logger, "Error in randomvote for server %s: %s", server.guild_id, e)
                    if not is_expected_failure(e):
                        return

    async def _randomvote_for_server(self, server: ServerData):
        logger.info("Tache randomvote lancée pour le serveur %s", server.guild_id)
        await self.ensure_state(server)
        message_id = server.vote_infos.get("message_id")
        track_id = server.vote_infos.get("track_id")
        if not message_id or not track_id:
            if not server.daily_vote:
                return  # switched off: no vote open, none to open
            logger.warning(
                "Pas de vote en cours pour le serveur %s, lancement d'un nouveau vote",
                server.guild_id,
            )
            await self._start_new_vote(server)
            return
        logger.debug("message_id: %s", message_id)
        logger.debug("track_id: %s", track_id)
        channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
        if channel is None:
            raise LookupError(f"salon {server.channel_id} introuvable")
        message = await channel.fetch_message(message_id)
        if message is None:
            # Deleted, or left in the channel used before: nobody can vote on it any
            # more, and reading it failed at every run. The next vote opens.
            logger.warning(
                "Serveur %s : le message du vote en cours (%s) n'existe plus, nouveau vote",
                server.guild_id,
                message_id,
            )
            await self._delete_low_vote_reminder(server, channel)
            await self._forget_daily_vote(server)
            await self._start_new_vote(server)
            return
        logger.debug("message : %s", str(message.id))
        votes = await server.repo.get_votes_doc(track_id)
        song = await server.repo.get_playlist_item(track_id)
        logger.debug("song : %s\ntrack_id : %s", song, track_id)
        if song is None or votes is None:
            # The song left the playlist (or its vote record is gone) while the
            # vote was open: nothing to close, open the next one.
            logger.warning(
                "Serveur %s : la chanson du vote en cours (%s) n'existe plus, nouveau vote",
                server.guild_id,
                track_id,
            )
            await self._forget_daily_vote(server)
            await self._start_new_vote(server)
            return
        track = await track_of(server, song)
        tally = tally_daily_votes(votes["votes"], server.discord2name)
        outcome = daily_outcome(tally)
        total_votes = tally.total
        streak = VoteStreak.of(server.vote_infos)
        today = clock.local_now().strftime("%Y-%m-%d")
        extensions = int(server.vote_infos.get("extensions") or 0)
        tonight = streak.after(today, in_time=outcome != "extend" and not extensions)
        if outcome == "extend":
            new_time = self._next_vote_time()
            embed_original = copy_embed(message.embeds[0])
            embed_original.title = (
                f"Vote prolongé jusqu'à "
                f"{timestamp_converter(new_time).format(TimestampStyles.RelativeTime)}"
            )
            embed_original.timestamp = Timestamp.fromdatetime(new_time)
            # Posted without its extract (Spotify had none to give then): try again.
            preview_file = await add_missing_preview(embed_original, track_id)
            content = (
                f"Pas assez de votes ({total_votes}/{MIN_VOTES}), "
                f"le vote est prolongé de 24h !\n"
                f"On **conserve** cette chanson dans la playlist ? "
                f"(poke {credit(song['added_by'])})"
            )
            if server.shows_streak and (line := streak_over_line(streak, tonight)):
                content += f"\n{line}"
            await edit_message_if_changed(
                message,
                content=content,
                embeds=[embed_original],
                files=[preview_file] if preview_file else None,
                logger=logger,
            )
            logger.info(f"Vote prolongé de 24h car seulement {total_votes} votes")
            # Not for a vote opened today (``/nextvote``): its first day isn't over.
            if server.shows_member_streaks and not extensions and votes.get("date") != today:
                await server.repo.keep_first_voters(track_id)
            extensions += 1
            # A streak that ends does so once its end is said: had the edit failed,
            # the run tried again would still have it to announce.
            server.vote_infos.update({"extensions": extensions, **tonight.fields()})
            await self.save_voteinfos(server)
            if should_send_low_vote_reminder(extensions, server.vote_reminder_every_days):
                await self._send_low_vote_reminder(
                    server, channel, message, song, total_votes, extensions, new_time
                )
            return

        logger.debug(
            "keep : %s\nremove : %s\nmenfou : %s", tally.conserver, tally.supprimer, tally.menfou
        )

        # Counted before the closing, saved with it: if the closing fails half-way
        # (the song already gone), the run tried again finds the evening counted.
        server.vote_infos.update(tonight.fields())
        await self._unpin_daily_vote(server, message)
        await self._delete_low_vote_reminder(server, channel)
        await self._close_daily_vote(server, message, track_id, song, track, tally, outcome)
        # Recorded before the next vote opens: if opening it fails, the next
        # run opens one rather than read a closed vote whose song may be gone.
        await self._forget_daily_vote(server)
        await self._start_new_vote(server)

    async def _unpin_daily_vote(self, server: ServerData, message) -> None:
        """Unpin the closing poll. Never fails the vote cycle.

        A pin left behind is cosmetic, and a run tried again after an outage may
        find the poll already unpinned.
        """
        try:
            await message.unpin()
        except Exception as e:
            logger.warning(
                "Impossible de désépingler le vote %s (serveur %s) : %s",
                message.id,
                server.guild_id,
                e,
            )

    async def _forget_daily_vote(self, server: ServerData) -> None:
        """Record that no daily vote is open."""
        server.vote_infos.update(
            {"message_id": None, "track_id": None, "extensions": 0, "reminder_message_id": None}
        )
        await self.save_voteinfos(server)

    async def _close_daily_vote(
        self, server: ServerData, message, track_id: str, song: dict, track: dict, tally, outcome
    ) -> None:
        """Show the result on the poll and remove the song when it lost."""
        removed = outcome == "remove"
        content = "La chanson a été supprimée." if removed else "La chanson a été conservée."
        embed, _ = await embed_song(
            song=song,
            track=track,
            embedtype=EmbedType.VOTE_LOSE if removed else EmbedType.VOTE_WIN,
            time=Timestamp.now(),
            guild_id=server.guild_id,
        )
        await edit_message_if_changed(
            message,
            content=content,
            embeds=[
                embed,
                await embed_message_vote(
                    keep=tally.conserver,
                    remove=tally.supprimer,
                    menfou=tally.menfou,
                    users=tally.voters,
                    kind="error" if removed else "success",
                    guild_id=server.guild_id,
                ),
            ],
            components=[],
            logger=logger,
        )
        if removed:
            await server.repo.remove_playlist_item(track_id, clock.now())
            await server.repo.set_vote_state(track_id, "supprimée")
        else:
            await server.repo.set_vote_state(track_id, "conservée")
        logger.info(content)
        if removed:
            await self._check_playlist_changes_for_server(server)

    async def _send_low_vote_reminder(
        self,
        server: ServerData,
        channel,
        message,
        song: dict,
        total_votes: int,
        extensions: int,
        deadline: datetime,
    ):
        """Post a fresh reminder under an under-voted poll, replacing the previous one.

        Extending the poll only edits its message, which notifies nobody, hence
        a new message. The previous reminder is deleted so the channel keeps a
        single one per poll.
        """
        await self._delete_low_vote_reminder(server, channel)
        role = f"<@&{server.vote_reminder_role_id}> " if server.vote_reminder_role_id else ""
        days = f"{extensions} jour{'s' if extensions > 1 else ''}"
        reminder = await channel.send(
            content=(
                f"{role}📢 Rappel : le vote sur la chanson du jour est prolongé depuis {days} "
                f"faute de votes ({total_votes}/{MIN_VOTES}) ! "
                f"Prochaine clôture "
                f"{timestamp_converter(deadline).format(TimestampStyles.RelativeTime)}. "
                f"(poke {credit(song['added_by'])})"
            ),
            reply_to=message,
        )
        server.vote_infos["reminder_message_id"] = str(reminder.id)
        await self.save_voteinfos(server)
        logger.info(
            "Rappel de vote envoyé pour le serveur %s (%s jours de prolongation)",
            server.guild_id,
            extensions,
        )

    async def _delete_low_vote_reminder(self, server: ServerData, channel):
        """Delete the last low-vote reminder, if any. Never fails the vote cycle."""
        reminder_id = server.vote_infos.get("reminder_message_id")
        if not reminder_id:
            return
        server.vote_infos["reminder_message_id"] = None
        try:
            reminder = await channel.fetch_message(reminder_id)
            if reminder:
                await reminder.delete()
        except Exception as e:
            logger.warning(
                "Impossible de supprimer le rappel de vote %s (serveur %s) : %s",
                reminder_id,
                server.guild_id,
                e,
            )

    def _next_vote_time(self) -> datetime:
        """When the daily vote closes: the vote task's next run (it is running)."""
        next_run = self.randomvote.next_run
        if next_run is None:
            raise RuntimeError("the daily vote task is not running")
        return next_run

    async def _start_new_vote(self, server: ServerData):
        """Pick a fresh track (not previously voted on) and open a new poll.

        Once every track of the playlist has been put to the vote, no poll
        opens: the previous one is forgotten, so the next run tries again (a
        song added since then can be drawn). A server whose daily vote is
        switched off (``voteEnabled``) opens none: the vote that was open ran
        to its end as usual.
        """
        if not server.daily_vote:
            logger.info(
                "Serveur %s : vote quotidien désactivé, pas de nouveau vote", server.guild_id
            )
            return
        track_id = pick_vote_track(
            await server.repo.playlist_track_ids(), await server.repo.voted_track_ids()
        )
        if track_id is None:
            logger.warning(
                "Serveur %s : toutes les chansons de la playlist ont déjà été votées",
                server.guild_id,
            )
            await self._forget_daily_vote(server)
            return
        logger.info("Chanson tirée au sort : %s", track_id)
        song = await server.repo.get_playlist_item(track_id)
        if song is None:  # removed from the playlist since the draw: the next run draws again
            return
        track = await track_of(server, song)
        channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
        if channel is None:
            logger.warning("Spotify: le salon du serveur %s est introuvable", server.guild_id)
            return
        embed, file = await embed_song(
            song=song,
            track=track,
            embedtype=EmbedType.VOTE,
            time=self._next_vote_time(),
            guild_id=server.guild_id,
        )
        content = (
            f"On **conserve** cette chanson dans la playlist ? (poke {credit(song['added_by'])})"
        )
        line = streak_line(VoteStreak.of(server.vote_infos))
        if line and server.shows_streak:
            content += f"\n{line}"
        message = await channel.send(
            content=content,
            embeds=[embed],
            components=daily_vote_buttons(),
            files=[file] if file else None,
        )
        # Recorded as soon as it is posted: if what follows fails, a retry sees
        # the vote open and doesn't post a second poll.
        server.vote_infos.update(
            {
                "message_id": str(message.id),
                "track_id": track_id,
                "extensions": 0,
                "reminder_message_id": None,
            }
        )
        await self.save_voteinfos(server)
        await server.repo.init_vote_doc(
            track_id,
            {
                "name": (
                    f"{', '.join(artist['name'] for artist in track['artists'])} - {track['name']}"
                ),
                "date": clock.local_now().strftime("%Y-%m-%d"),
                "added_by": song["added_by"],
                "votes": {},
            },
        )
        await message.pin()
        await channel.purge(deletion_limit=1, after=message)

    @component_callback(DAILY_VOTE_RE)
    async def on_daily_vote(self, ctx: ComponentContext):
        """A click on the daily poll: keep, remove, don't care, or take the vote back."""
        match = DAILY_VOTE_RE.match(ctx.custom_id)
        if match is None:  # the regex routed it here
            return
        choice = match.group(1)
        server = self.get_server(guild_id_of(ctx))
        await self.ensure_state(server)
        user_id = str(ctx.author.id)
        if await vote_cooldown.is_on_cooldown(user_id):
            await send_error(ctx, TOO_FAST)
            return
        await vote_cooldown.record(user_id)
        message_id = server.vote_infos.get("message_id")
        track_id = server.vote_infos.get("track_id")
        message = message_of(ctx)
        if not (message_id and track_id and int(message.id) == int(message_id)):
            await send_error(ctx, "Ce vote est terminé : vote sur celui du jour, épinglé.")
            return
        if choice == "annuler":
            votes = await server.repo.remove_vote(track_id, user_id)
        else:
            votes = await server.repo.record_vote(track_id, user_id, choice)
        if votes is None:  # its record is gone: the poll closed meanwhile
            await send_error(ctx, "Ce vote est terminé : vote sur celui du jour, épinglé.")
            return
        tally = tally_daily_votes(votes["votes"], server.discord2name)
        logger.info(
            "Vote %s : %s conserver, %s supprimer, %s menfou",
            choice,
            tally.conserver,
            tally.supprimer,
            tally.menfou,
        )
        embed = copy_embed(message.embeds[0])
        total = tally.total
        embed.fields[
            4
        ].value = f"{total} vote{'s' if total > 1 else ''} ({', '.join(tally.voters)})"
        await edit_message_if_changed(message, embeds=[embed], logger=logger)
        if choice == "annuler":
            await ctx.send("Ton vote a bien été annulé ! 🗳️", ephemeral=True)
        else:
            answer = f"Ton vote pour **{choice}** cette musique a bien été pris en compte ! 🗳️"
            if server.shows_member_streaks:
                line = member_streak_line(await server.repo.votes_in_a_row(user_id))
                answer += f"\n{line}" if line else ""
            await ctx.send(answer, ephemeral=True)

    async def upgrade_daily_vote_buttons(self, server: ServerData) -> bool:
        """Give the open poll the prefixed buttons, once (P48); whether it was edited.

        A poll posted before them carries bare ids (``conserver``…) that no
        callback answers any more.
        """
        message_id = server.vote_infos.get("message_id")
        if not message_id:
            return False
        channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
        if channel is None:
            return False
        message = await channel.fetch_message(message_id)
        if message is None or not has_legacy_ids(message, LEGACY_DAILY_IDS):
            return False
        await edit_message_if_changed(message, components=daily_vote_buttons(), logger=logger)
        logger.info("Serveur %s : boutons du vote du jour mis à jour", server.guild_id)
        return True

    async def _nextvote(self, ctx: SlashContext):
        """Dev-only: force an immediate close+restart of the daily vote cycle.

        It closes the vote of every guild, not only the dev guild's: being a
        member there isn't enough, the author must be a bot developer.
        """
        if str(ctx.author.id) not in configured_developer_ids():
            await ctx.send("Commande réservée aux développeurs du bot.", ephemeral=True)
            return
        # A run takes longer than the 3 s Discord gives for an answer: without
        # this, the reply failed ("Unknown interaction") after the vote went through.
        await ctx.defer(ephemeral=True)
        await self.randomvote()
        await ctx.send("Vote forcé", ephemeral=True)

    # Registered only when a dev guild is configured — see DEV_GUILD in
    # _common.py for why an unset one must not reach the decorator.
    if DEV_GUILD:
        nextvote = slash_command(
            name="nextvote",
            description="Force le prochain vote PAS TOUCHE",
            scopes=guild_scopes([DEV_GUILD]),
        )(_nextvote)
