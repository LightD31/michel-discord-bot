"""The server's Spotify login: tell its members before it ends, and when it did.

Spotify ends a login six months after an admin connected the account
(``src/integrations/spotify.py``). The playlist and the votes then stop, which
nobody was told: on 2026-12-07 they stopped for eleven days. Each notice goes
once per login to the server's Spotify channel, with a button to the module page.
"""

from datetime import UTC, datetime

from interactions import Button, ButtonStyle, Embed, IntervalTrigger, Task, TimestampStyles
from interactions.client.utils import timestamp_converter

from src.core import log_context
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
from ._common import SERVERS, ServerData, global_config

logger = logutil.init_logger(__name__)


def login_notice_card(notice: LoginNotice) -> Embed:
    """What the server's Spotify channel is told."""
    if notice.kind == NOTICE_REJECTED:
        return card(
            "moduleSpotify",
            "error",
            title="🔌 Spotify est déconnecté",
            description=(
                "Spotify a mis fin à ma connexion : la playlist et les votes sont en pause.\n"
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
            f"le {when.format(TimestampStyles.LongDate)}. Sans elle, la playlist et les votes "
            "se mettent en pause.\n"
            "Un administrateur peut reconnecter le compte dès maintenant depuis la page du "
            "module Spotify, dans le tableau de bord : c'est reparti pour six mois."
        ),
    )


class AccountMixin(SpotifyBase):
    """Watches each server's login."""

    @Task.create(IntervalTrigger(minutes=10))
    async def check_login(self):
        for server in SERVERS.values():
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
        url = module_page_url(global_config(), server.guild_id, "moduleSpotify")
        button = Button(style=ButtonStyle.URL, label="Reconnecter Spotify", url=url)
        # Remembered first: a notice that can't be recorded would come back every ten minutes.
        await run_spotify(remember_login_notice, server.guild_id, notice.kind)
        try:
            await channel.send(
                embeds=[login_notice_card(notice)],
                components=[button] if url else None,
                allowed_mentions=NO_PINGS,
            )
        except Exception:
            await run_spotify(remember_login_notice, server.guild_id, notice.kind, sent=False)
            raise
        logger.info("Spotify login notice (%s) sent to %s", notice.kind, server.guild_id)
