"""Spotify, one account per server (P36). No Discord imports.

Each server that runs the Spotify module brings a Spotify app
(``moduleSpotify.spotifyClientId`` / ``spotifyClientSecret``) and connects an
account from its module page (``src/webui/routes/spotify.py``). The account's
token is kept in ``data/spotify/<guild>.json``, readable by the bot only. No
server ever reads or writes another's playlists through someone else's account.

Since 2026 Spotify ends a login :data:`LOGIN_LIFETIME` after the account was
connected, however often it is used, and a member can revoke it at any time. The
token file also keeps when the account was connected, whether Spotify has since
refused the login (the server then counts as not connected, and Spotify isn't
asked again) and which notices were sent about it
(``extensions/spotify/account.py``). Connecting again starts afresh.

spotipy is synchronous: every call is a blocking ``requests`` round trip. Called
from a coroutine, that freezes the whole bot: no gateway heartbeat, no
interaction, no task, until the watchdog restarts the process. So coroutines
use :func:`spotify_for` (``await spotify_for(guild_id).track(...)``), which
runs each call on a dedicated worker thread. :func:`blocking_client`, the
underlying synchronous client, is for code that already runs on that thread.

That thread is every server's, so a call never waits on it: spotipy's retries,
which on a 429 sleep for as long as Spotify asks, are off. A limited server gets
:class:`SpotifyLimited` at once, and again without a request until its wait is
over; the others go on.
"""

import asyncio
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import requests
import spotipy
from spotipy.exceptions import SpotifyOauthError

from src.core import logging as logutil
from src.core.backup_format import write_private_json
from src.core.config import ModuleConfig, config_store
from src.core.errors import NotConnected, RateLimited, register_expected_failure
from src.core.health import health, http_outcome

logger = logutil.init_logger(__name__)

SPOTIFY_SCOPE = (
    "playlist-modify-private playlist-read-private "
    "playlist-modify-public playlist-read-collaborative"
)
TOKEN_DIR = Path("data/spotify")
CALLBACK_PATH = "/spotify/auth/callback"

# https://developer.spotify.com/blog/2026-06-18-refresh-token-expiration
LOGIN_LIFETIME = timedelta(days=180)
# How long before the end the server is told.
LOGIN_NOTICE = timedelta(days=14)
NOTICE_EXPIRING = "expiring"
NOTICE_REJECTED = "rejected"
# Seconds a request may take, for a token as for a call: they hold the only worker.
REQUEST_TIMEOUT = 10
# How long a limited server waits when Spotify doesn't say (it counts over 30 s).
DEFAULT_PAUSE = 30.0
# What the bot adds to spotipy's token, kept when spotipy refreshes it.
_LOGIN_FIELDS = ("authorized_at", "rejected_at", "notices")


class SpotifyNotConnected(NotConnected):
    """The server has no Spotify app, or no account connected to it."""

    def __init__(self) -> None:
        super().__init__("Spotify")


class SpotifyLimited(RateLimited, spotipy.SpotifyException):
    """The server's Spotify app made too many calls: none until *retry_in* seconds from now."""

    def __init__(self, retry_in: float) -> None:
        spotipy.SpotifyException.__init__(self, 429, -1, "rate limited")
        RateLimited.__init__(self, "Spotify", retry_in)


def token_path(guild_id: object) -> Path:
    """Where *guild_id*'s account token is kept (the id, as digits, names the file)."""
    return TOKEN_DIR / f"{int(str(guild_id))}.json"


def app_credentials(guild_id: object) -> tuple[str, str]:
    """The server's Spotify app, read even while the module is off (to connect first)."""
    settings = ModuleConfig("moduleSpotify").saved(guild_id)
    return (
        str(settings.get("spotifyClientId") or "").strip(),
        str(settings.get("spotifyClientSecret") or "").strip(),
    )


class _AccountFile(spotipy.CacheHandler):
    """The server's token file, written ``0600``.

    Missing, or refused by Spotify, it raises :class:`SpotifyNotConnected`:
    spotipy would otherwise ask for an authorization code on stdin and hang the
    Spotify worker. With *new_login*, what is saved is an account just
    connected, not the known one's refreshed token.
    """

    def __init__(self, path: Path, *, new_login: bool = False) -> None:
        self.path = path
        self.new_login = new_login

    def stored(self) -> dict[str, Any] | None:
        try:
            token = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            logger.warning("Spotify token %s unreadable: %s", self.path, e)
            return None
        return token if isinstance(token, dict) else None

    def get_cached_token(self) -> dict[str, Any]:
        token = self.stored()
        if token is None or token.get("rejected_at"):
            raise SpotifyNotConnected()
        return token

    def save_token_to_cache(self, token_info: dict[str, Any]) -> None:
        if self.new_login:
            login: dict[str, Any] = {"authorized_at": int(time.time())}
        else:
            known = self.stored() or {}
            login = {name: known[name] for name in _LOGIN_FIELDS if name in known}
        write_private_json(self.path, {**token_info, **login})

    def update(self, **fields: Any) -> None:
        """Change *fields* of the stored login; nothing while there is none."""
        token = self.stored()
        if token is not None:
            write_private_json(self.path, {**token, **fields})


def callback_uri() -> str:
    """The dashboard's callback, which each server's app lists (``webui.baseUrl`` + path)."""
    base = str(config_store.get().get("config", {}).get("webui", {}).get("baseUrl") or "")
    return base.rstrip("/") + CALLBACK_PATH


def build_oauth(guild_id: object, *, new_login: bool = False) -> spotipy.SpotifyOAuth:
    """The server's :class:`spotipy.SpotifyOAuth`, from its live settings.

    spotipy wants the redirect URI even to refresh a token, which doesn't send
    it: without a ``webui.baseUrl`` the bare path stands in. *new_login* is for
    exchanging the code of an account being connected.
    """
    client_id, client_secret = app_credentials(guild_id)
    return spotipy.SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=callback_uri(),
        scope=SPOTIFY_SCOPE,
        open_browser=False,
        requests_timeout=REQUEST_TIMEOUT,
        cache_handler=_AccountFile(token_path(guild_id), new_login=new_login),
    )


def is_connected(guild_id: object) -> bool:
    """Whether the server has its app and an account Spotify still accepts (no API call)."""
    if not all(app_credentials(guild_id)):
        return False
    token = _AccountFile(token_path(guild_id)).stored()
    return token is not None and not token.get("rejected_at")


def _login_end(token: dict[str, Any]) -> int | None:
    """When Spotify ends the login (epoch seconds); ``None`` if it predates the record."""
    authorized_at = token.get("authorized_at")
    if not isinstance(authorized_at, int | float):
        return None
    return int(authorized_at + LOGIN_LIFETIME.total_seconds())


@dataclass(frozen=True)
class LoginNotice:
    """Something to tell the server about its login."""

    kind: str  # NOTICE_EXPIRING or NOTICE_REJECTED
    expires_at: int = 0  # epoch seconds, for NOTICE_EXPIRING


def due_login_notice(guild_id: object) -> LoginNotice | None:
    """The notice the server should get now and hasn't had yet."""
    if not all(app_credentials(guild_id)):
        return None
    token = _AccountFile(token_path(guild_id)).stored()
    if token is None:
        return None
    sent = token.get("notices") or ()
    if token.get("rejected_at"):
        return None if NOTICE_REJECTED in sent else LoginNotice(NOTICE_REJECTED)
    end = _login_end(token)
    if end is None or NOTICE_EXPIRING in sent:
        return None
    if time.time() < end - LOGIN_NOTICE.total_seconds():
        return None
    return LoginNotice(NOTICE_EXPIRING, end)


def remember_login_notice(guild_id: object, kind: str, *, sent: bool = True) -> None:
    """Record that *kind* was sent (or wasn't after all). On the Spotify worker."""
    account = _AccountFile(token_path(guild_id))
    notices = set((account.stored() or {}).get("notices") or ())
    account.update(notices=sorted(notices | {kind} if sent else notices - {kind}))


# One client per server and app, built on first use. Keyed by the app too, so
# credentials changed on the dashboard take effect at the next call.
_clients: dict[tuple[str, str, str], spotipy.Spotify] = {}
_clients_lock = threading.Lock()


def blocking_client(guild_id: object) -> spotipy.Spotify:
    """The server's synchronous client: only for code on the Spotify worker."""
    guild = str(guild_id)
    client_id, client_secret = app_credentials(guild)
    if not client_id or not client_secret:
        raise SpotifyNotConnected()
    key = (guild, client_id, client_secret)
    with _clients_lock:
        client = _clients.get(key)
        if client is None:
            for old in [k for k in _clients if k[0] == guild]:
                del _clients[old]
            client = spotipy.Spotify(
                auth_manager=build_oauth(guild),
                language="fr",
                requests_timeout=REQUEST_TIMEOUT,
                # Its own session retries, and sleeps, on the worker. Setting its counts
                # to 0 isn't enough: every 5xx then reads as a 429, without its headers.
                requests_session=requests.Session(),
            )
            _clients[key] = client
        return client


def reset_client(guild_id: object) -> None:
    """Forget the server's client, so the next call rebuilds it (after a new connection)."""
    with _clients_lock:
        for key in [k for k in _clients if k[0] == str(guild_id)]:
            del _clients[key]


# One worker: Spotify calls stay in order and never race each other on a
# token refresh or its file (spotipy isn't thread-safe there), and none of
# them runs on an event loop. Loop-agnostic, so the bot loop and the Web UI's
# uvicorn loop share it.
_SPOTIFY_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="spotify")


async def run_spotify[T](func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run a blocking spotipy-related call on the Spotify worker thread."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_SPOTIFY_EXECUTOR, lambda: func(*args, **kwargs))


# When each limited app may call again (``time.monotonic``), by client id: Spotify
# counts by app. Only the worker touches it.
_limited_until: dict[str, float] = {}


def _pause(error: spotipy.SpotifyException) -> float:
    """The seconds a 429 asks to wait (``Retry-After``)."""
    try:
        return max(float((error.headers or {}).get("Retry-After") or DEFAULT_PAUSE), 1.0)
    except ValueError:
        return DEFAULT_PAUSE


def _send(client: spotipy.Spotify, guild_id: str, method: str, *args: Any, **kwargs: Any) -> Any:
    """One call, counted by what came of it (``michel_spotify_calls_total``)."""
    try:
        answer = getattr(client, method)(*args, **kwargs)
    except spotipy.SpotifyException as e:
        limited = e.http_status == 429
        health.record_spotify(
            guild_id, method, "limited" if limited else http_outcome(e.http_status)
        )
        raise
    except requests.exceptions.RequestException:
        health.record_spotify(guild_id, method, http_outcome(None))
        raise
    health.record_spotify(guild_id, method, http_outcome(200))
    return answer


def _call(guild_id: str, method: str, *args: Any, **kwargs: Any) -> Any:
    """One call of the server's client, on the Spotify worker.

    While the server's app is limited, nothing is sent: :class:`SpotifyLimited`.

    Spotify answering that the login is over (``invalid_grant``: six months
    passed, or it was revoked) is recorded, and raised as the server not being
    connected: no retry can bring it back.
    """
    client = blocking_client(guild_id)
    client_id, _ = app_credentials(guild_id)
    left = _limited_until.get(client_id, 0.0) - time.monotonic()
    if left > 0:
        raise SpotifyLimited(left)
    try:
        return _send(client, guild_id, method, *args, **kwargs)
    except spotipy.SpotifyException as e:
        if e.http_status != 429:
            raise
        pause = _pause(e)
        _limited_until[client_id] = time.monotonic() + pause
        logger.warning("Spotify limits server %s: no call for %.0f s", guild_id, pause)
        raise SpotifyLimited(pause) from e
    except SpotifyOauthError as e:
        if e.error != "invalid_grant":
            raise
        _AccountFile(token_path(guild_id)).update(rejected_at=int(time.time()))
        logger.warning("Spotify ended the login of %s: %s", guild_id, e.error_description)
        raise SpotifyNotConnected() from e


class SpotifyClient:
    """``await spotify_for(guild_id).<method>(...)`` for every :class:`spotipy.Spotify` method.

    The client is looked up inside the worker: building it reads the token
    file. A server with no app, no account, or one whose login Spotify ended
    raises :class:`SpotifyNotConnected`.
    """

    def __init__(self, guild_id: object) -> None:
        self.guild_id = str(guild_id)

    def __getattr__(self, name: str) -> Callable[..., Any]:
        async def call(*args: Any, **kwargs: Any) -> Any:
            return await run_spotify(_call, self.guild_id, name, *args, **kwargs)

        call.__name__ = name
        return call


def spotify_for(guild_id: object) -> SpotifyClient:
    """The server's Spotify account, every call on the worker thread."""
    return SpotifyClient(guild_id)


# What a failed Spotify call raises: spotipy wraps HTTP errors, but connection
# errors and timeouts come straight from its transport (requests) — they are
# not the builtin ConnectionError.
SPOTIFY_ERRORS: tuple[type[Exception], ...] = (
    spotipy.SpotifyException,
    requests.exceptions.RequestException,
)

# The same, no account connected or an app Spotify refuses: the playlist goes on without it.
SPOTIFY_UNAVAILABLE: tuple[type[Exception], ...] = (
    SpotifyNotConnected,
    SpotifyOauthError,
    *SPOTIFY_ERRORS,
)


def is_spotify_outage(error: BaseException) -> bool:
    """A transport failure, a rate limit or a 5xx from Spotify: not a bug in the bot."""
    if isinstance(error, requests.exceptions.RequestException):
        return True
    status = getattr(error, "http_status", None) or 0
    return isinstance(error, spotipy.SpotifyException) and (status == 429 or status >= 500)


register_expected_failure(is_spotify_outage)


def get_token_status(guild_id: object) -> dict[str, Any]:
    """The server's connection as its token file says, without any API call."""
    if not all(app_credentials(guild_id)):
        return {"configured": False, "authorized": False}
    oauth = build_oauth(guild_id)
    token = _AccountFile(token_path(guild_id)).stored()
    if not token:
        return {"configured": True, "authorized": False}
    if token.get("rejected_at"):
        return {"configured": True, "authorized": False, "rejected_at": token["rejected_at"]}
    return {
        "configured": True,
        "authorized": True,
        "expires_at": token.get("expires_at"),
        "scope": token.get("scope"),
        "is_expired": oauth.is_token_expired(token),
        "login_expires_at": _login_end(token),
    }


async def fetch_account_summary(guild_id: object) -> dict[str, Any] | None:
    """``{id, display_name}`` of the server's connected account, or ``None``."""
    try:
        me = await spotify_for(guild_id).current_user()
    except Exception as e:
        logger.warning("Failed to fetch the Spotify account of %s: %s", guild_id, e)
        return None
    if not me:
        return None
    return {"id": me.get("id"), "display_name": me.get("display_name")}


def spotifymongoformat(track, user=None, spotify2discord=None):
    """Flatten a Spotify track payload into the document shape stored in MongoDB.

    Accepts both playlist-item payloads (``{"track": {...}, "added_at": ...}``)
    and raw track payloads. ``user`` overrides the ``added_by`` attribution;
    otherwise ``spotify2discord`` is used to map the Spotify uploader to a
    Discord user id.
    """
    inner = track.get("track") or track
    if not user:
        uploader = track["added_by"]["id"]
        user = spotify2discord.get(uploader, uploader)
    return {
        "_id": str(inner.get("id")),
        "added_by": str(user),
        "added_at": track.get("added_at", datetime.now(UTC)),
        "duration_ms": inner["duration_ms"],
        "name": inner["name"],
        "artists": [artist.get("name") for artist in inner["artists"]],
        "album": inner["album"].get("name"),
        **_details(inner),
    }


def _details(track: dict[str, Any]) -> dict[str, str]:
    """``{"isrc": …, "image": …, "id_fr": …}``: its id on every service, its cover, its French id.

    ``id_fr`` only when it isn't the track's own (``SpotifyTarget.list_items``).
    """
    isrc = (track.get("external_ids") or {}).get("isrc")
    image = cover_url(track)
    return {
        **({"isrc": str(isrc).upper()} if isrc else {}),
        **({"image": image} if image else {}),
        **({"id_fr": track["id_fr"]} if track.get("id_fr") else {}),
    }


def cover_url(track: dict[str, Any]) -> str:
    """The track's album cover, ``""`` when Spotify gives none."""
    images = (track.get("album") or {}).get("images") or []
    return str(images[0].get("url") or "") if images else ""
