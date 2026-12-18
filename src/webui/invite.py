"""The link that adds Michel to a server (``/invite``, ``routes/frontend.py``).

It asks for what the modules use, never ``ADMINISTRATOR``: whoever adds the bot
sees the list on Discord's page and can untick some of it. The channel rights
come from the "Santé" card's own lists, so a module that starts needing one is
covered as soon as it is declared there.
"""

from functools import reduce
from operator import or_
from urllib.parse import urlencode

from interactions import Permissions

from src.webui.auth import DISCORD_OAUTH2_URL
from src.webui.guild_health import MODULE_PERMISSIONS, REQUIRED_PERMISSIONS, THREAD_SEND

SCOPES = "bot applications.commands"

# What the bot does besides posting in a channel.
ACTIONS: tuple[Permissions, ...] = (
    Permissions.ADD_REACTIONS,  # "feur", the AI answers
    Permissions.USE_EXTERNAL_EMOJIS,  # an admin's own emoji in a message or a button
    Permissions.MENTION_EVERYONE,  # the pings an admin writes in a module's message
    Permissions.SEND_POLLS,  # /sondage
    Permissions.PIN_MESSAGES,  # the vote of the day, the leaderboard
    Permissions.CREATE_EVENTS,  # Twitch and Zevent plannings
    Permissions.MANAGE_ROLES,  # role menus, XP and birthday roles, /verrouiller
    Permissions.MANAGE_CHANNELS,  # /mode-lent, /verrouiller
    Permissions.MANAGE_THREADS,  # /mode-lent in a thread
    Permissions.CREATE_PRIVATE_THREADS,  # /verrouiller denies it: a bot only sets rights it has
    Permissions.KICK_MEMBERS,  # /expulser
    Permissions.BAN_MEMBERS,  # /bannir, /debannir
    Permissions.MODERATE_MEMBERS,  # /exclure, the automatic filters
)

INVITE_PERMISSIONS = int(
    reduce(
        or_,
        (
            *(flag for flag, _ in (*REQUIRED_PERMISSIONS, THREAD_SEND)),
            *(flag for needs in MODULE_PERMISSIONS.values() for _, flag, _ in needs),
            *ACTIONS,
        ),
    )
)


def invite_url(client_id: str) -> str:
    """Discord's page adding the app *client_id* to a server of the visitor's choice."""
    params = {"client_id": client_id, "scope": SCOPES, "permissions": INVITE_PERMISSIONS}
    return f"{DISCORD_OAUTH2_URL}?{urlencode(params)}"


__all__ = ["INVITE_PERMISSIONS", "invite_url"]
