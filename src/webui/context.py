"""Shared context + helpers for Web UI routers.

The FastAPI app factory builds a :class:`WebUIContext` from the bot handle,
event loop, and OAuth client, then passes it to each router's
``create_router(ctx)`` factory. Routers use the context to call bot
coroutines from the WebUI thread and to enforce auth (admin / developer).

Extracted from ``src/webui/app.py`` in Phase 5 so route definitions live in
focused modules (``routes/`` and ``sse/``) instead of one 1 000-line file.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, Request

from src.core import logging as logutil
from src.core.errors import DatabaseError
from src.webui.auth import DiscordOAuth, Session
from src.webui.guild_access import GuildAccess, is_guild_id, read_guild_access
from src.webui.ratelimit import TrustedProxies

logger = logutil.init_logger("webui.context")

COOKIE_NAME = "michel_session"

# How long a live permission check is reused. Bounds how long a demoted (or
# banned) member keeps managing a guild from the dashboard.
GUILD_ACCESS_TTL_SECONDS = 60.0
# Budget for reading one member from the bot (cache, else one API call).
GUILD_ACCESS_TIMEOUT_SECONDS = 10.0
# Budget for a route's Discord work on the bot loop (list channels, post a menu…).
BOT_CALL_TIMEOUT_SECONDS = 30.0


class ConfigViews:
    """Reads of one server's saved settings, for the routes (P49).

    Mixed into :class:`WebUIContext` and the tests' ``FakeWebUI``: both answer
    ``get_full_config()``, and these read through it.
    """

    def get_full_config(self) -> dict[str, Any]:
        raise NotImplementedError

    def server_settings(self, server_id: str) -> dict[str, Any]:
        """``servers.<id>`` as saved; ``{}`` when the server has none."""
        server = self.get_full_config().get("servers", {}).get(str(server_id))
        return server if isinstance(server, dict) else {}

    def module_settings(self, server_id: str, module_name: str) -> dict[str, Any]:
        """A module's saved settings in a server, even while it is off; ``{}`` when none."""
        settings = self.server_settings(server_id).get(module_name)
        return settings if isinstance(settings, dict) else {}


@dataclass
class WebUIContext(ConfigViews):
    """Everything a route handler needs besides the request itself."""

    bot: Any
    bot_loop: asyncio.AbstractEventLoop | None
    oauth: DiscordOAuth
    # Which peers' X-Forwarded-* headers may be believed; see ratelimit.py.
    trusted_proxies: TrustedProxies = field(default_factory=TrustedProxies)
    # (guild_id, user_id) → (checked_at monotonic, access); see guild_access().
    _access_cache: dict[tuple[str, str], tuple[float, GuildAccess]] = field(
        default_factory=dict, repr=False
    )

    # --- Bot loop dispatch -------------------------------------------

    def bot_loop_alive(self) -> bool:
        """True if the bot's event loop is still running and accepting work."""
        return self.bot_loop is not None and not self.bot_loop.is_closed()

    def require_bot_loop(self) -> asyncio.AbstractEventLoop:
        """Return the bot loop or raise 503 if it's gone (no bot, or loop closed)."""
        if not self.bot or not self.bot_loop_alive():
            raise HTTPException(status_code=503, detail="Bot non disponible")
        assert self.bot_loop is not None
        return self.bot_loop

    async def run_on_bot_loop(self, func, *args, timeout: float, **kwargs) -> Any:
        """Run *func* on the bot's event loop and await its result from here.

        The Web UI serves requests on its own uvicorn loop in a daemon thread,
        so anything that touches the running client — the aiohttp session, the
        interaction registry, ``Task.start()`` — has to be dispatched onto the
        bot loop instead of being called inline. *func* may be a plain callable
        or return an awaitable; both are resolved on the bot loop.

        Raises ``HTTPException(503)`` if the bot loop is gone, ``TimeoutError``
        if the loop doesn't get to the call in time, and otherwise whatever
        *func* raises.
        """
        loop = self.require_bot_loop()

        async def _runner() -> Any:
            result = func(*args, **kwargs)
            if inspect.isawaitable(result):
                result = await result
            return result

        future = asyncio.run_coroutine_threadsafe(_runner(), loop)
        return await asyncio.wait_for(asyncio.wrap_future(future), timeout=timeout)

    async def call_bot(
        self, func, *args, what: str, timeout: float = BOT_CALL_TIMEOUT_SECONDS, **kwargs
    ) -> Any:
        """:meth:`run_on_bot_loop` for route handlers, with HTTP-shaped failures.

        An ``HTTPException`` or a ``DatabaseError`` raised by *func* passes
        through (the app answers the latter 503); a bot that doesn't
        answer within *timeout* is a 504; anything else is logged with *what*
        and becomes a 500 whose message stays generic — exception text can
        carry internals (hosts, ids, driver errors) and belongs in the logs.
        """
        try:
            return await self.run_on_bot_loop(func, *args, timeout=timeout, **kwargs)
        except (HTTPException, DatabaseError):
            raise  # a DatabaseError is the app's 503 (src/webui/errors.py)
        except TimeoutError as e:
            logger.error("Bot call timed out after %.0fs: %s", timeout, what)
            raise HTTPException(status_code=504, detail="Le bot ne répond pas — réessaie.") from e
        except Exception as e:
            logger.exception("Bot call failed: %s", what)
            raise HTTPException(
                status_code=500, detail="Erreur interne — détails dans les logs du bot."
            ) from e

    # --- Config I/O ---------------------------------------------------

    def get_full_config(self) -> dict:
        """Load the full config from disk; tolerate a missing file."""
        from src.core.config import load_full_config

        return load_full_config() or {"config": {}, "servers": {}}

    def save_config(self, data: dict) -> None:
        """Persist *data* atomically and notify ConfigStore subscribers.

        Raises an ``HTTPException`` carrying the underlying cause so dashboard
        saves surface an actionable message instead of a blind 500.
        """
        from src.core.config import config_store

        if not data.get("config") and not data.get("servers"):
            # An empty payload means the config file was unreadable when the
            # request loaded it — saving would wipe the real config.
            raise HTTPException(
                status_code=503,
                detail=(
                    "Configuration en mémoire vide (fichier illisible ?) — "
                    "sauvegarde refusée pour ne pas écraser config/config.json."
                ),
            )

        try:
            config_store.save_full(data)
        except Exception as e:
            self._raise_save_error(e)

    def mutate_config(self, mutator) -> dict:
        """Read-modify-write the config atomically (see ``ConfigStore.mutate``).

        Prefer this over ``get_full_config()`` + ``save_config()`` in routes:
        the mutator runs against a fresh read under the write lock, so a
        concurrent save can't be silently overwritten.
        """
        from src.core.config import config_store
        from src.core.errors import ConfigError

        try:
            return config_store.mutate(mutator)
        except ConfigError as e:
            raise HTTPException(
                status_code=503,
                detail=(
                    "config/config.json illisible ou vide — "
                    "modification refusée pour ne pas écraser la configuration."
                ),
            ) from e
        except HTTPException:
            raise
        except Exception as e:
            self._raise_save_error(e)
            raise  # unreachable — _raise_save_error always raises

    @staticmethod
    def _raise_save_error(e: Exception) -> None:
        logger.exception("Config save failed")
        # The exception text (paths, OS messages) stays in the logs.
        detail = f"Échec d'écriture de config/config.json ({type(e).__name__}). Voir les logs."
        if isinstance(e, PermissionError):
            detail += (
                " — le dossier config/ n'est pas inscriptible par l'utilisateur du "
                "conteneur (uid 1000). Sur l'hôte : chown -R 1000:1000 ./config"
            )
        raise HTTPException(status_code=500, detail=detail) from e

    # --- Session / authorization -------------------------------------

    def get_session(self, request: Request) -> Session | None:
        token = request.cookies.get(COOKIE_NAME)
        if not token:
            return None
        return self.oauth.get_session(token)

    def require_session(self, request: Request) -> Session:
        session = self.get_session(request)
        if not session:
            raise HTTPException(status_code=401, detail="Non authentifié")
        return session

    def is_admin_user(self, session: Session) -> bool:
        """Admin if user has MANAGE_GUILD/ADMINISTRATOR on any bot guild.

        A coarse gate from the login-time OAuth snapshot, for endpoints that
        expose nothing guild-specific (module list, schemas). Anything tied to
        one guild goes through :meth:`require_guild_admin`, which checks live.
        """
        if self.oauth.is_developer(session):
            return True
        if self.bot and self.bot.guilds:
            bot_guild_ids = {str(g.id) for g in self.bot.guilds}
            managed = self.oauth.get_user_managed_guilds(session)
            return any(g["id"] in bot_guild_ids for g in managed)
        return False

    def require_admin(self, request: Request) -> Session:
        session = self.require_session(request)
        if not self.is_admin_user(session):
            raise HTTPException(status_code=403, detail="Accès réservé aux administrateurs")
        return session

    async def guild_access(self, session: Session, guild_id: str | int) -> GuildAccess:
        """The user's live standing in *guild_id*, cached for a minute.

        Read from the bot on its own loop (see :mod:`src.webui.guild_access`),
        never from the login-time OAuth snapshot. Raises ``HTTPException(503)``
        when the bot can't answer: authorization fails closed.
        """
        key = (str(guild_id), str(session.user_id))
        now = time.monotonic()
        cached = self._access_cache.get(key)
        if cached is not None and now - cached[0] < GUILD_ACCESS_TTL_SECONDS:
            return cached[1]
        try:
            access = await self.run_on_bot_loop(
                read_guild_access,
                self.bot,
                guild_id,
                session.user_id,
                timeout=GUILD_ACCESS_TIMEOUT_SECONDS,
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(
                "Live permission check failed for user %s on guild %s: %s",
                session.user_id,
                guild_id,
                e,
            )
            raise HTTPException(
                status_code=503,
                detail="Impossible de vérifier tes permissions sur ce serveur — réessaie.",
            ) from e
        for stale in [
            k for k, (at, _) in self._access_cache.items() if now - at >= GUILD_ACCESS_TTL_SECONDS
        ]:
            del self._access_cache[stale]
        self._access_cache[key] = (now, access)
        return access

    async def user_manages_guild(self, session: Session, guild_id: str | int) -> bool:
        """True if the user owns/administers/manages *this* guild right now (or is developer).

        Without a bot client (standalone dashboard) the login-time OAuth
        snapshot is the only source; with one, the live member is authoritative.
        """
        if self.oauth.is_developer(session):
            return True
        if not self.bot:
            managed = {g["id"] for g in self.oauth.get_user_managed_guilds(session)}
            return str(guild_id) in managed
        return (await self.guild_access(session, guild_id)).manages_guild

    async def require_guild_admin(self, request: Request, guild_id: str | int) -> Session:
        """Per-guild authorization — managing one guild grants nothing on the others.

        Also the gate on the id's spelling: every per-guild route uses the id
        from its path as a key in config.json and as a database name, so one
        guild spelled two ways ("123", "0123") would be two guilds there.
        """
        session = self.require_session(request)
        if not is_guild_id(str(guild_id)):
            raise HTTPException(status_code=404, detail="Serveur non trouvé")
        if not await self.user_manages_guild(session, guild_id):
            raise HTTPException(
                status_code=403, detail="Accès réservé aux administrateurs de ce serveur"
            )
        return session

    async def user_is_member(self, session: Session, guild_id: str | int) -> bool:
        """True if the user is a member of *guild_id* right now (read live, like the admin check).

        Developers get no pass here: the member space shows one's own data,
        which exists only where one is a member.
        """
        if not self.bot:
            return any(str(g.get("id")) == str(guild_id) for g in session.guilds)
        return (await self.guild_access(session, guild_id)).is_member

    async def require_guild_member(self, request: Request, guild_id: str | int) -> Session:
        """The member tier: the session's user is a member of *guild_id*, read live.

        One tier below :meth:`require_guild_admin`. A route behind it acts on
        the session's own user id only, never on an id from the request.
        """
        session = self.require_session(request)
        if not is_guild_id(str(guild_id)):
            raise HTTPException(status_code=404, detail="Serveur non trouvé")
        if not await self.user_is_member(session, guild_id):
            raise HTTPException(status_code=403, detail="Tu n'es pas membre de ce serveur.")
        return session

    def require_developer(self, request: Request) -> Session:
        session = self.require_session(request)
        if not self.oauth.is_developer(session):
            raise HTTPException(status_code=403, detail="Accès réservé au développeur")
        return session

    # --- Extension introspection -------------------------------------

    def _loaded_extensions(self) -> list[Any]:
        """The bot's loaded extension instances (a copy: the bot loop may load or unload)."""
        if not self.bot or not hasattr(self.bot, "ext"):
            return []
        return list(self.bot.ext.values())

    def get_extension_module_paths(self) -> list[str]:
        """Return module paths (e.g. ``extensions.tricount``) for loaded extensions."""
        return [extension_path(ext) for ext in self._loaded_extensions()]

    def section_extensions(self, section: str) -> list[str]:
        """The loaded extensions that take the global *section* when they load.

        They declare it in ``GLOBAL_SECTIONS``; saving the section reloads them.
        """
        return [
            extension_path(ext)
            for ext in self._loaded_extensions()
            if section in getattr(ext, "GLOBAL_SECTIONS", ())
        ]

    def extension_method(self, module_key: str, name: str) -> Any:
        """The bound method *name* of the loaded extension declaring *module_key*, or None.

        For a dashboard action whose state lives in the extension itself (the
        Zevent tracker's caches): the route calls it through ``call_bot``
        without importing the extension. Anything else the route needs goes
        in ``src/discord_ext/``.
        """
        for ext in self._loaded_extensions():
            if module_key in declared_modules(ext):
                method = getattr(ext, name, None)
                if callable(method):
                    return method
        return None

    def module_extension_map(self, *, on_save: bool = False) -> dict[str, list[str]]:
        """Map each module key to the loaded extensions that declare it in ``MODULE_KEYS``.

        E.g. ``{"moduleTricount": ["extensions.tricount"]}``. A module can back
        several extensions: ``moduleUtils`` is read by admin, polls and reminders.
        An extension that isn't loaded reads nothing, so it isn't listed.

        With *on_save*, only the extensions a plain save must reload: those
        declaring ``RELOAD_ON_SAVE`` because they take their config when they
        load. The others read it live (``src.core.config.ModuleConfig``).
        """
        mapping: dict[str, list[str]] = {}
        for ext in self._loaded_extensions():
            if on_save and not reloads_on_save(ext):
                continue
            path = extension_path(ext)
            for key in declared_modules(ext):
                paths = mapping.setdefault(key, [])
                if path not in paths:
                    paths.append(path)
        for paths in mapping.values():
            paths.sort()
        return mapping


def extension_path(ext: Any) -> str:
    """The module path an extension instance was loaded from (``extensions.xp``)."""
    return str(getattr(ext, "extension_name", None) or type(ext).__module__)


def declared_modules(ext: Any) -> tuple[str, ...]:
    """The per-guild config modules an extension reads (its ``MODULE_KEYS``)."""
    return tuple(getattr(ext, "MODULE_KEYS", ()))


def reloads_on_save(ext: Any) -> bool:
    """Whether an extension takes its config at load, so a save must reload it."""
    return getattr(ext, "RELOAD_ON_SAVE", False) is True
