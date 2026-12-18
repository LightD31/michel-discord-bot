"""Tell the bot's owner that Twitch ended the bot's login.

The account is the whole bot's (``src/integrations/twitch_auth.py``), so this is
a private message, not one in a server. Every extension using the account calls
:func:`tell_twitch_login_ended`; only one message is sent per login.
"""

from interactions import Button, ButtonStyle, Client, Embed
from interactions.client.errors import Forbidden

from src.core import logging as logutil
from src.core.config import global_config
from src.core.dashboard_links import dashboard_link
from src.core.logging import log_failure
from src.discord_ext.look import card
from src.discord_ext.messages import fetch_user_safe
from src.integrations import twitch_auth

logger = logutil.init_logger(__name__)


def _recipients() -> list[str]:
    """The bot's owner, or its developers when no owner is set."""
    config = global_config()
    owner = str((config.get("discord") or {}).get("ownerId") or "").strip()
    if owner:
        return [owner]
    developers = (config.get("webui") or {}).get("developerUserIds")
    return [str(i).strip() for i in developers] if isinstance(developers, list) else []


def twitch_login_ended_card() -> Embed:
    return card(
        "moduleTwitch",
        "error",
        title="🔌 Twitch est déconnecté",
        description=(
            "Twitch a mis fin à ma connexion : les notifications de live et l'état des lives "
            "Streamlabs sont en pause, sur tous les serveurs.\n"
            "Tu peux reconnecter le compte depuis les réglages globaux du tableau de bord, "
            "section Twitch."
        ),
    )


async def tell_twitch_login_ended(bot: Client) -> None:
    """Send the message, once per ended login. Never raises."""
    if not twitch_auth.claim_end_notice():
        return
    url = dashboard_link(global_config(), "#/global?section=twitch")
    button = Button(style=ButtonStyle.URL, label="Reconnecter Twitch", url=url)
    sent = retry = False
    for user_id in _recipients():
        _, user = await fetch_user_safe(bot, user_id)
        if user is None:
            retry = True
            continue
        try:
            await user.send(
                embeds=[twitch_login_ended_card()], components=[button] if url else None
            )
            sent = True
        except Forbidden:  # their private messages are closed: trying again won't open them
            logger.warning("Twitch login notice refused by %s (private messages closed)", user_id)
        except Exception as e:
            log_failure(logger, "Twitch login notice to %s not sent: %s", user_id, e)
            retry = True
    if retry and not sent:
        twitch_auth.release_end_notice()
