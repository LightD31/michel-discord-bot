"""FastAPI app factory.

Thin glue: builds the :class:`~src.webui.context.WebUIContext` and mounts the
domain-specific routers from ``src/webui/routes/`` and ``src/webui/sse/``.

The frontend catch-all router must be mounted **last** so API routes match
first.
"""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.core import incidents
from src.core import logging as logutil
from src.core.config import config_write_error, global_config
from src.webui.auth import DiscordOAuth
from src.webui.context import WebUIContext
from src.webui.errors import install_error_handlers
from src.webui.log_handler import WebUILogHandler, install_log_handler
from src.webui.mutation_limit import MutationRateLimitMiddleware
from src.webui.ratelimit import TrustedProxies
from src.webui.request_guard import RequestGuardMiddleware
from src.webui.routes import (
    achievements as achievements_routes,
)
from src.webui.routes import (
    agenda as agenda_routes,
)
from src.webui.routes import (
    ai as ai_routes,
)
from src.webui.routes import (
    audit as audit_routes,
)
from src.webui.routes import (
    auth as auth_routes,
)
from src.webui.routes import (
    backups as backups_routes,
)
from src.webui.routes import (
    bot as bot_routes,
)
from src.webui.routes import (
    bot_messages as bot_messages_routes,
)
from src.webui.routes import (
    checks as checks_routes,
)
from src.webui.routes import (
    config as config_routes,
)
from src.webui.routes import (
    config_history as config_history_routes,
)
from src.webui.routes import (
    extensions as extensions_routes,
)
from src.webui.routes import (
    frontend as frontend_routes,
)
from src.webui.routes import (
    gazette as gazette_routes,
)
from src.webui.routes import (
    giveaways as giveaways_routes,
)
from src.webui.routes import (
    health as health_routes,
)
from src.webui.routes import (
    incidents as incidents_routes,
)
from src.webui.routes import (
    lldap as lldap_routes,
)
from src.webui.routes import (
    me as me_routes,
)
from src.webui.routes import (
    me_modules as me_modules_routes,
)
from src.webui.routes import (
    me_tricount as me_tricount_routes,
)
from src.webui.routes import (
    members as members_routes,
)
from src.webui.routes import (
    moderation as moderation_routes,
)
from src.webui.routes import (
    module_copy as module_copy_routes,
)
from src.webui.routes import (
    module_pages as module_pages_routes,
)
from src.webui.routes import (
    onboarding as onboarding_routes,
)
from src.webui.routes import (
    overview as overview_routes,
)
from src.webui.routes import (
    public as public_routes,
)
from src.webui.routes import (
    rolemenus as rolemenus_routes,
)
from src.webui.routes import (
    secretsanta as secretsanta_routes,
)
from src.webui.routes import (
    servers as servers_routes,
)
from src.webui.routes import (
    shlink as shlink_routes,
)
from src.webui.routes import (
    spotify as spotify_routes,
)
from src.webui.routes import (
    spotify_mirror as spotify_mirror_routes,
)
from src.webui.routes import (
    suggestions as suggestions_routes,
)
from src.webui.routes import (
    template_tests as template_tests_routes,
)
from src.webui.routes import (
    twitch as twitch_routes,
)
from src.webui.routes import (
    uptime as uptime_routes,
)
from src.webui.routes import (
    xp as xp_routes,
)
from src.webui.security_headers import SecurityHeadersMiddleware
from src.webui.sse import logs as logs_sse

logger = logutil.init_logger("webui.app")

# How often the background task evicts expired sessions (memory + MongoDB).
_SESSION_CLEANUP_INTERVAL_SECONDS = 1800.0


async def _session_cleanup_loop(oauth: DiscordOAuth) -> None:
    while True:
        await asyncio.sleep(_SESSION_CLEANUP_INTERVAL_SECONDS)
        try:
            await oauth.purge_expired()
        except Exception as e:
            logger.warning("Session cleanup tick failed: %s", e)


def create_app(bot=None, bot_loop=None) -> FastAPI:
    """Create and configure the FastAPI application.

    Args:
        bot: The ``interactions.py`` Client instance (optional, for live data).
        bot_loop: The event loop the bot runs on — required to invoke bot
            coroutines from the WebUI's thread.
    """
    write_err = config_write_error()
    if write_err:
        logger.error(
            "Le dossier config/ n'est pas inscriptible (%s) — toutes les sauvegardes du "
            "dashboard échoueront. Sur l'hôte : chown -R 1000:1000 ./config",
            write_err,
        )

    config = global_config()
    webui_config = config.get("webui", {})
    discord_config = config.get("discord", {})

    client_id = webui_config.get("clientId") or discord_config.get("clientId", "")
    client_secret = webui_config.get("clientSecret", "")
    base_url = str(webui_config.get("baseUrl") or "").rstrip("/")
    if not base_url:
        logger.error(
            "webui.baseUrl n'est pas renseignée : la connexion Discord ne peut pas revenir "
            "sur le dashboard."
        )
    redirect_uri = f"{base_url}/auth/callback"

    oauth = DiscordOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        shared_guild_ids=(lambda: [str(g.id) for g in bot.guilds]) if bot else None,
    )

    # Install WebUI log handler on first app creation.
    if not WebUILogHandler.get_instance():
        install_log_handler(max_entries=2000)
    # Each server's last failures, for its admins (P21).
    incidents.install()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Runs on uvicorn's own loop: restore persisted sessions so a bot
        # restart doesn't log every admin out, then keep them pruned.
        try:
            from src.webui.sessions import SessionRepository

            await SessionRepository().ensure_indexes()
        except Exception as e:
            logger.warning("Web UI session TTL index setup failed: %s", e)
        await oauth.restore_sessions()
        cleanup_task = asyncio.create_task(_session_cleanup_loop(oauth))
        try:
            yield
        finally:
            cleanup_task.cancel()

    # No docs and no schema: the API is the SPA's, not a public one to map out.
    app = FastAPI(
        title="Michel Bot Dashboard",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    ctx = WebUIContext(
        bot=bot,
        bot_loop=bot_loop,
        oauth=oauth,
        trusted_proxies=TrustedProxies(webui_config.get("trustedProxies") or None),
    )
    # The context, for what drives the app from outside (the browser smoke test).
    app.state.webui = ctx
    install_error_handlers(app)
    app.add_middleware(MutationRateLimitMiddleware, trusted_proxies=ctx.trusted_proxies)
    app.add_middleware(RequestGuardMiddleware, trusted_proxies=ctx.trusted_proxies)
    app.add_middleware(SecurityHeadersMiddleware, trusted_proxies=ctx.trusted_proxies)

    # Order: API routers first, frontend catch-all last.
    app.include_router(auth_routes.create_router(ctx))
    app.include_router(config_routes.create_router(ctx))
    app.include_router(servers_routes.create_router(ctx))
    app.include_router(module_copy_routes.create_router(ctx))
    app.include_router(members_routes.create_router(ctx))
    app.include_router(rolemenus_routes.create_router(ctx))
    app.include_router(moderation_routes.create_router(ctx))
    app.include_router(secretsanta_routes.create_router(ctx))
    app.include_router(gazette_routes.create_router(ctx))
    app.include_router(giveaways_routes.create_router(ctx))
    app.include_router(suggestions_routes.create_router(ctx))
    app.include_router(module_pages_routes.create_router(ctx))
    app.include_router(lldap_routes.create_router(ctx))
    app.include_router(backups_routes.create_router(ctx))
    app.include_router(agenda_routes.create_router(ctx))
    app.include_router(achievements_routes.create_router(ctx))
    app.include_router(incidents_routes.create_router(ctx))
    app.include_router(audit_routes.create_router(ctx))
    app.include_router(health_routes.create_router(ctx))
    app.include_router(overview_routes.create_router(ctx))
    app.include_router(me_routes.create_router(ctx))
    app.include_router(me_modules_routes.create_router(ctx))
    app.include_router(me_tricount_routes.create_router(ctx))
    app.include_router(onboarding_routes.create_router(ctx))
    app.include_router(config_history_routes.create_router(ctx))
    app.include_router(checks_routes.create_router(ctx))
    app.include_router(template_tests_routes.create_router(ctx))
    app.include_router(bot_messages_routes.create_router(ctx))
    app.include_router(xp_routes.create_router(ctx))
    app.include_router(extensions_routes.create_router(ctx))
    app.include_router(spotify_routes.create_router(ctx))
    app.include_router(spotify_mirror_routes.create_router(ctx))
    app.include_router(twitch_routes.create_router(ctx))
    app.include_router(shlink_routes.create_router(ctx))
    app.include_router(ai_routes.create_router(ctx))
    app.include_router(uptime_routes.create_router(ctx))
    # Unauthenticated: the per-guild public XP / Spotify dashboards.
    app.include_router(public_routes.create_router(ctx))
    app.include_router(bot_routes.create_router(ctx))
    app.include_router(logs_sse.create_router(ctx))
    app.include_router(frontend_routes.create_router(ctx))

    return app
