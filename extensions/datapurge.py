"""Delete a guild's data 30 days after the bot leaves it.

The bot keeps a database per guild (``guild_<id>``) and its settings in
``config.json`` (``servers.<id>``), and the logins of the Spotify and YouTube
accounts its admins connected in ``data/``. Nothing used to remove them when the bot
was kicked or the guild deleted, so they stayed for good, against what
``Privacy.md`` promises. Now:

* leaving a guild schedules its purge (``global.guild_purges``), and a guild
  the bot has data for but isn't in at startup (left while the bot was down)
  is scheduled then;
* a guild seen again (rejoined, or back after an outage) cancels it;
* a daily task deletes the guild's settings, its logins and its database once due
  (:data:`features.datapurge.PURGE_DELAY`).
"""

import os

from interactions import Client, Extension, Task, TimeTrigger, listen
from interactions.api.events import GuildAvailable, GuildJoin, GuildLeft

from features.datapurge import GuildPurgeRepository
from features.userdata import DeparturesRepository
from src.core import clock
from src.core import logging as logutil
from src.core.config import config_store
from src.core.db import mongo_manager
from src.core.errors import DatabaseError
from src.core.logging import log_failure
from src.integrations import spotify, youtube_playlists

logger = logutil.init_logger(os.path.basename(__file__))


def present_guild_ids(bot) -> set[str]:
    """Every guild the bot is in, unavailable ones included (READY lists them all)."""
    ids = getattr(getattr(bot, "user", None), "_guild_ids", None)
    if ids:
        return {str(gid) for gid in ids}
    return {str(g.id) for g in getattr(bot, "guilds", []) or []}


def drop_guild_settings(guild_id: str) -> None:
    """Remove ``servers.<guild_id>`` from ``config.json``."""

    def mutator(data: dict) -> None:
        (data.get("servers") or {}).pop(str(guild_id), None)

    config_store.mutate(mutator)


# The integrations keeping a login per guild, in ``TOKEN_DIR/<guild id>.json``.
ACCOUNTS = (spotify, youtube_playlists)


def guilds_with_logins() -> set[str]:
    """Every guild a Spotify or YouTube login is kept for."""
    files = (path for service in ACCOUNTS for path in service.TOKEN_DIR.glob("*.json"))
    return {path.stem for path in files if path.stem.isdecimal()}


def forget_logins(guild_id: str) -> None:
    """Delete the Spotify and YouTube logins kept for *guild_id*."""
    for service in ACCOUNTS:
        service.token_path(guild_id).unlink(missing_ok=True)


class DataPurgeExtension(Extension):
    """Schedules, cancels and runs the purge of the guilds the bot left."""

    MODULE_KEYS = ()

    def __init__(self, bot: Client):
        self.bot: Client = bot
        self.repo = GuildPurgeRepository()

    @listen()
    async def on_startup(self) -> None:
        present = present_guild_ids(self.bot)
        try:
            await self.repo.cancel(sorted(present))
            stored = set(await mongo_manager.guild_ids_with_data()) | guilds_with_logins()
            for guild_id in sorted(stored - present):
                await self.repo.schedule(guild_id, clock.now())
                logger.info("Guild %s: the bot isn't in it, its data is due for deletion", guild_id)
        except DatabaseError as e:
            logger.warning("Guild data purges not checked at startup: %s", e)
        if not self.purge_left_guilds.running:
            self.purge_left_guilds.start()

    @listen(GuildLeft)
    async def on_guild_left(self, event: GuildLeft) -> None:
        guild_id = str(event.guild_id)
        await self.repo.schedule(guild_id, clock.now())
        logger.info("Left guild %s: its data will be deleted in 30 days", guild_id)

    @listen(GuildJoin)
    async def on_guild_join(self, event: GuildJoin) -> None:
        if await self.repo.cancel([str(event.guild_id)]):
            logger.info("Back in guild %s: its data is kept", event.guild_id)

    @listen(GuildAvailable)
    async def on_guild_available(self, event: GuildAvailable) -> None:
        await self.repo.cancel([str(event.guild_id)])

    @Task.create(TimeTrigger(hour=4, minute=41, utc=False))
    async def purge_left_guilds(self) -> None:
        """Daily: delete the data of the guilds left more than 30 days ago."""
        present = present_guild_ids(self.bot)
        for guild_id in await self.repo.due(clock.now()):
            if guild_id in present:  # back without an event we saw
                await self.repo.cancel([guild_id])
                continue
            # One try per guild: a failure keeps its purge pending, and the next ones run.
            try:
                await self._purge(guild_id)
            except Exception as e:
                log_failure(logger, "Data of guild %s not deleted yet: %s", guild_id, e)

    async def _purge(self, guild_id: str) -> None:
        """Delete everything kept for *guild_id*."""
        # The settings first, so that no task refreshes a login after its deletion, nor
        # writes to the database once it is gone; the database last, with the pending
        # purge: a failure before it is retried.
        drop_guild_settings(guild_id)
        forget_logins(guild_id)
        await self.repo.purge(guild_id)
        await DeparturesRepository().cancel_guild(guild_id)  # nothing left to forget there
        logger.info("Guild %s: data, settings and logins deleted, 30 days after leaving", guild_id)


def setup(bot: Client) -> None:
    DataPurgeExtension(bot)
