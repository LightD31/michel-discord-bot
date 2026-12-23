"""The server's logins: tell its members when one ended, and before Spotify's does.

Spotify ends a login six months after an admin connected the account
(``src/integrations/spotify.py``). Its copy of the playlist then stops, which
nobody was told: on 2026-12-07 it stopped for eleven days. Each notice goes
once per login to the server's Spotify channel, with a button to the module page.

YouTube and Deezer, where the playlist is copied, give no date: the copies' task
(``mirror.py``) finds out, and :func:`send_copy_login_ended` says it.
"""

from datetime import UTC, datetime
from typing import Any

from interactions import (
    Button,
    ButtonStyle,
    Client,
    Embed,
    IntervalTrigger,
    Task,
    TimestampStyles,
)
from interactions.client.utils import timestamp_converter

from features.spotify.mirror_targets import SERVICE_NAMES
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.logging import log_failure
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.look import card
from src.discord_ext.mentions import NO_PINGS
from src.integrations.spotify import (
    NOTICE_REJECTED,
    LoginNotice,
    due_login_notice,
    remember_login_notice,
    run_spotify,
)
from src.webui.public_links import module_page_url

from ._base import SpotifyBase
from ._common import ServerData, active_servers, global_config

logger = logutil.init_logger(__name__)


def login_notice_card(notice: LoginNotice) -> Embed:
    """What the server's Spotify channel is told."""
    if notice.kind == NOTICE_REJECTED:
        return card(
            "moduleSpotify",
            "error",
            title="🔌 Spotify est déconnecté",
            description=(
                "Spotify a mis fin à ma connexion : la playlist n'y est plus tenue à jour. "
                "Les votes et les ajouts continuent ici, et Spotify se rattrapera une fois "
                "reconnecté.\n"
                "Un administrateur peut reconnecter le compte depuis la page du module Spotify, "
                "dans le tableau de bord."
            ),
        )
    when = timestamp_converter(datetime.fromtimestamp(notice.expires_at, UTC))
    return card(
        "moduleSpotify",
        "warning",
        title="⏳ Spotify sera bientôt déconnecté",
        description=(
            f"Ma connexion à Spotify se termine {when.format(TimestampStyles.RelativeTime)}, "
            f"le {when.format(TimestampStyles.LongDate)}. Sans elle, la playlist n'y est plus "
            "tenue à jour.\n"
            "Un administrateur peut reconnecter le compte dès maintenant depuis la page du "
            "module Spotify, dans le tableau de bord : c'est reparti pour six mois."
        ),
    )


def copy_login_ended_card(name: str) -> Embed:
    """What the channel is told when *name* (YouTube, Deezer) ended the login."""
    return card(
        "moduleSpotify",
        "error",
        title=f"🔌 {name} est déconnecté",
        description=(
            f"{name} a mis fin à ma connexion : la copie de la playlist est en pause.\n"
            "Un administrateur peut reconnecter le compte depuis la page du module Spotify, "
            "dans le tableau de bord."
        ),
    )


async def _post(channel: Any, server: ServerData, embed: Embed, name: str) -> None:
    url = module_page_url(global_config(), server.guild_id, "moduleSpotify")
    button = Button(style=ButtonStyle.URL, label=f"Reconnecter {name}", url=url)
    await channel.send(
        embeds=[embed], components=[button] if url else None, allowed_mentions=NO_PINGS
    )


async def send_copy_login_ended(bot: Client, server: ServerData, service: str) -> None:
    """Tell the server, once, that *service* ended the login its copy runs on.

    From the second refused run on: a service can answer oddly once. A server
    whose copy never worked isn't told: its admin is setting it up.
    """
    state = await server.repo.mirror_state(service) or {}
    if not state.get("account_id"):
        return
    ended = state.get("login_ended")
    if not ended:
        await server.repo.set_mirror_login_ended(service, clock.now(), told=False)
        return
    if ended.get("told"):
        return
    channel = await fetch_guild_channel(bot, server.guild_id, server.channel_id)
    if channel is None:
        return
    name = SERVICE_NAMES[service]
    await server.repo.set_mirror_login_ended(service, ended["at"], told=True)
    try:
        await _post(channel, server, copy_login_ended_card(name), name)
    except Exception:
        await server.repo.set_mirror_login_ended(service, ended["at"], told=False)
        raise
    logger.info("%s login notice sent to %s", name, server.guild_id)


class AccountMixin(SpotifyBase):
    """Watches each server's login."""

    @Task.create(IntervalTrigger(minutes=10))
    async def check_login(self):
        for server in active_servers():
            with log_context.scope(guild_id=server.guild_id):
                try:
                    await self._tell_about_login(server)
                except Exception as e:
                    log_failure(
                        logger, "Spotify login notice of %s not sent: %s", server.guild_id, e
                    )

    async def _tell_about_login(self, server: ServerData) -> None:
        notice = due_login_notice(server.guild_id)
        if notice is None:
            return
        channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
        if channel is None:
            return  # nowhere to say it: the dashboard does
        # Remembered first: a notice that can't be recorded would come back every ten minutes.
        await run_spotify(remember_login_notice, server.guild_id, notice.kind)
        try:
            await _post(channel, server, login_notice_card(notice), "Spotify")
        except Exception:
            await run_spotify(remember_login_notice, server.guild_id, notice.kind, sent=False)
            raise
        logger.info("Spotify login notice (%s) sent to %s", notice.kind, server.guild_id)
