"""The bot's Twitch account, connected from the dashboard (P29). No Discord imports.

EventSub and Streamlabs' live status need a *user* token, kept in
:data:`TOKEN_PATH`. A developer connects the account in the dashboard's global
settings: an OAuth authorization-code flow whose callback writes the file
(:func:`save_tokens`), and the extensions log their client in with it
(:func:`bind_account`). twitchAPI's own ``UserAuthenticationStorageHelper``
isn't used: whatever goes wrong, an outage included, it logs in through a
browser on the bot's machine, which a container doesn't have.

When Twitch refuses the refresh token for good (revoked, password changed), the
file says so (``ended_at``): the account then counts as not connected, and the
bot's owner is told once (``src/discord_ext/twitch_login.py``). Connecting again
writes a new file.

The bot's Twitch clients are :class:`BotTwitch`: twitchAPI's own waits for ever
once a token refresh has failed.

Twitch's endpoints come from twitchAPI (``TWITCH_AUTH_BASE_URL``). The client
secret only travels in a POST body, never in a URL.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from twitchAPI.helper import TWITCH_AUTH_BASE_URL
from twitchAPI.twitch import Twitch
from twitchAPI.type import (
    AuthScope,
    InvalidRefreshTokenException,
    InvalidTokenException,
    MissingScopeException,
    UnauthorizedException,
)

from src.core import logging as logutil
from src.core.backup_format import write_private_json
from src.core.config import global_config
from src.core.errors import IntegrationError
from src.core.http import http_client

logger = logutil.init_logger(__name__)

TOKEN_PATH = Path("data/twitchcreds.json")
SCOPES = [AuthScope.USER_READ_SUBSCRIPTIONS]


class TwitchNotConnected(IntegrationError):
    """No usable Twitch user token: a developer must connect the account.

    *ended*: there was one, and Twitch ended its login.
    """

    def __init__(self, *, ended: bool = False) -> None:
        super().__init__(
            "Twitch n'est pas connecté : un développeur peut le connecter depuis les "
            "réglages globaux du tableau de bord (section Twitch)."
        )
        self.ended = ended


class TwitchAuthError(IntegrationError):
    """Twitch refused the code exchange, or answered something unexpected."""


def app_credentials() -> tuple[str, str]:
    """The bot's Twitch application (global section ``twitch``), ``("", "")`` when unset."""
    section = global_config().get("twitch") or {}
    return str(section.get("twitchClientId") or ""), str(section.get("twitchClientSecret") or "")


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    """Where to send the developer: Twitch's consent page, back to *redirect_uri*."""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scope.value for scope in SCOPES),
        "state": state,
        "force_verify": "true",  # show which account is being connected
    }
    return f"{TWITCH_AUTH_BASE_URL}authorize?{urlencode(params)}"


async def exchange_code(
    client_id: str, client_secret: str, code: str, redirect_uri: str
) -> tuple[str, str]:
    """Trade the authorization *code* for an access and a refresh token."""
    session = await http_client.session()
    form = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    async with session.post(f"{TWITCH_AUTH_BASE_URL}token", data=form) as response:
        data = await response.json(content_type=None)
        if response.status != 200 or not isinstance(data, dict):
            raise TwitchAuthError(f"échange du code refusé (HTTP {response.status})")
    token, refresh = data.get("access_token"), data.get("refresh_token")
    if not isinstance(token, str) or not isinstance(refresh, str):
        raise TwitchAuthError("réponse de Twitch sans jeton")
    return token, refresh


def save_tokens(token: str, refresh: str, path: Path | None = None) -> None:
    """Write the tokens :func:`bind_account` reads, ``0600``."""
    write_private_json(path or TOKEN_PATH, {"token": token, "refresh": refresh})


def _read(path: Path | None = None) -> dict[str, Any] | None:
    """The whole file, or ``None`` when it isn't usable."""
    try:
        data = json.loads((path or TOKEN_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("token") or not data.get("refresh"):
        return None
    return data


def stored_tokens(path: Path | None = None) -> dict[str, str] | None:
    """The stored ``{"token", "refresh"}``, or ``None`` when there is no usable file."""
    data = _read(path)
    return {"token": str(data["token"]), "refresh": str(data["refresh"])} if data else None


def _refused(error: Exception, used: str) -> TwitchNotConnected | None:
    """What Twitch refusing the refresh token *used* means, remembered when the login ended.

    ``None`` when another extension, or the dashboard, has just replaced it.
    """
    latest = _read()
    if latest is not None and latest["refresh"] != used:
        return None
    if (
        isinstance(error, InvalidRefreshTokenException)
        and "refresh token" not in str(error).lower()
    ):
        return TwitchNotConnected()  # the application's credentials, not the login
    if latest is not None and not latest.get("ended_at"):
        write_private_json(TOKEN_PATH, {**latest, "ended_at": int(time.time())})
        logger.warning("Twitch ended the bot's login: %s", error)
    return TwitchNotConnected(ended=True)


class BotTwitch(Twitch):
    """twitchAPI's client, whose token refreshes may fail without blocking it.

    The library takes a flag before a refresh and only clears it on success: after
    one failure, an outage included, every call needing a refresh waits for ever.
    Relies on its private state, pinned by ``uv.lock``. EventSub's thread shares
    the client, so the flag stays rather than an ``asyncio.Lock``.
    """

    async def refresh_used_token(self) -> None:
        """Raises :class:`TwitchNotConnected` when Twitch refuses the stored login."""
        if not self._has_user_auth or self._user_token_refresh_lock:
            await super().refresh_used_token()
            return
        used = str(self._user_auth_refresh_token)
        try:
            await super().refresh_used_token()
        except (InvalidRefreshTokenException, UnauthorizedException) as e:
            refused = _refused(e, used)
            if refused is not None:
                raise refused from e
            latest = stored_tokens()
            if latest is None:
                raise
            self._user_auth_token = latest["token"]
            self._user_auth_refresh_token = latest["refresh"]
        finally:
            self._user_token_refresh_lock = False

    async def _refresh_app_token(self) -> None:
        if self._app_token_refresh_lock:
            await super()._refresh_app_token()
            return
        try:
            await super()._refresh_app_token()
        finally:
            self._app_token_refresh_lock = False


async def bind_account(twitch: Twitch) -> None:
    """Log *twitch* in with the stored account, and keep the tokens it refreshes.

    Raises :class:`TwitchNotConnected` when only connecting the account again can
    help. An outage raises what the library raises: the login is still good.
    """

    async def keep(token: str, refresh: str) -> None:
        save_tokens(token, refresh)

    twitch.user_auth_refresh_callback = keep
    for _ in range(2):
        data = _read()
        if data is None or data.get("ended_at"):
            raise TwitchNotConnected(ended=data is not None)
        try:
            await twitch.set_user_authentication(data["token"], SCOPES, data["refresh"])
            return
        except (InvalidTokenException, MissingScopeException) as e:
            raise TwitchNotConnected() from e
        except (InvalidRefreshTokenException, UnauthorizedException) as e:
            refused = _refused(e, data["refresh"])
            if refused is not None:
                raise refused from e
    raise TwitchNotConnected()


def claim_end_notice() -> bool:
    """Whether the owner is still to be told that the login ended; they then count as told."""
    data = _read()
    if data is None or not data.get("ended_at") or data.get("told"):
        return False
    write_private_json(TOKEN_PATH, {**data, "told": True})
    return True


def release_end_notice() -> None:
    """The notice couldn't be sent: the next :func:`claim_end_notice` gets it."""
    data = _read()
    if data is not None and data.get("ended_at"):
        write_private_json(TOKEN_PATH, {**data, "told": False})


async def account_status(path: Path | None = None) -> dict[str, Any]:
    """What the dashboard shows: connected or not, as whom, with which scopes.

    The stored token is checked with Twitch (``/validate``). An expired one
    with a refresh token still counts as connected: the extensions refresh it
    when they start.
    """
    tokens = _read(path)
    if tokens is None:
        return {"connected": False}
    if tokens.get("ended_at"):
        return {"connected": False, "ended_at": tokens["ended_at"]}
    session = await http_client.session()
    headers = {"Authorization": f"OAuth {tokens['token']}"}
    async with session.get(f"{TWITCH_AUTH_BASE_URL}validate", headers=headers) as response:
        data = await response.json(content_type=None)
        status = response.status
    if status == 200 and isinstance(data, dict):
        return {
            "connected": True,
            "login": data.get("login"),
            "scopes": data.get("scopes") or [],
            "expires_in": data.get("expires_in"),
        }
    # 401: expired or revoked. The refresh token tells which, at the next start.
    return {"connected": True, "login": None, "scopes": [], "expires_in": 0, "stale": True}


__all__ = [
    "SCOPES",
    "TOKEN_PATH",
    "BotTwitch",
    "TwitchAuthError",
    "TwitchNotConnected",
    "account_status",
    "app_credentials",
    "authorize_url",
    "bind_account",
    "claim_end_notice",
    "exchange_code",
    "release_end_notice",
    "save_tokens",
    "stored_tokens",
]
