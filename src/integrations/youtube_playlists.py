"""A server's YouTube account, for its copy of the Spotify playlist. No Discord imports.

Not the YouTube notifications (``youtube.py``, an API key that only reads):
this writes a playlist, so it acts as a Google account the server's admins
connect from the Spotify module page (``src/webui/routes/spotify_mirror.py``),
with the server's own Google app (``moduleSpotify.youtubeClientId`` /
``youtubeClientSecret``) and OAuth endpoints (``googleAuthUrl``,
``googleTokenUrl``). The account's token is kept in
``data/youtube_mirror/<guild>.json``, ``0600``.

A playlist made with the YouTube Data API (``youtubeApiUrl``) is the same in
YouTube Music. Each change costs 50 of the app's 10,000 daily units, a read 1:
the API's quota caps a copy at about 200 changes a day. Finding a track goes
through YouTube Music's own search instead (the ``ytmusicapi`` library, no
account, no quota): its "songs" are the catalogue's tracks, where the API's
search, at 100 units, would find any upload. ytmusicapi is blocking, so it runs
on its own worker thread with a timeout.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from aiohttp import ClientError

from src.core import logging as logutil
from src.core.backup_format import make_private_dir, open_private
from src.core.config import ModuleConfig
from src.core.default_urls import GOOGLE_AUTH, GOOGLE_TOKEN, YOUTUBE_API, url_or_default
from src.core.errors import IntegrationError, NotConnected, register_expected_failure
from src.core.http import http_client

logger = logutil.init_logger(__name__)

Settings = dict[str, Any]

# A scope is a name that looks like a URL: never fetched.
SCOPE = "https://www.googleapis.com/auth/youtube"
TOKEN_DIR = Path("data/youtube_mirror")
CALLBACK_PATH = "/spotify/youtube/auth/callback"
# A search that takes longer is abandoned (its thread finishes on its own, within
# ytmusicapi's 30-second request timeout).
SEARCH_TIMEOUT = 45.0
# Refresh the access token this long before Google says it expires.
_EXPIRY_MARGIN = 120


class YoutubeNotConnected(NotConnected):
    """No Google app, no connected account, or Google revoked it."""

    def __init__(self, *, ended: bool = False) -> None:
        super().__init__("YouTube", ended=ended)


class YoutubeError(IntegrationError):
    """The YouTube Data API refused a call. *reason* is Google's (``quotaExceeded``…)."""

    def __init__(self, message: str, *, status: int, reason: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason

    @property
    def quota(self) -> bool:
        return self.reason in {"quotaExceeded", "dailyLimitExceeded"}

    @property
    def not_found(self) -> bool:
        return self.status == 404


def _is_outage(error: BaseException) -> bool:
    return isinstance(error, YoutubeError) and (error.status >= 500 or error.quota)


register_expected_failure(_is_outage)


# --- Settings and the token file ----------------------------------------------


def app_settings(guild_id: object) -> Settings:
    """The server's Spotify settings, read even while the module is off (to connect first)."""
    return ModuleConfig("moduleSpotify").saved(guild_id)


def _setting(settings: Settings, name: str) -> str:
    return str(settings.get(name) or "").strip()


def app_configured(settings: Settings) -> bool:
    return all(_setting(settings, name) for name in ("youtubeClientId", "youtubeClientSecret"))


def token_path(guild_id: object) -> Path:
    """Where *guild_id*'s token is kept (the id, as digits, names the file)."""
    return TOKEN_DIR / f"{int(str(guild_id))}.json"


def stored_token(guild_id: object) -> dict[str, Any] | None:
    try:
        token = json.loads(token_path(guild_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logger.warning("YouTube token of %s unreadable: %s", guild_id, e)
        return None
    if not isinstance(token, dict) or not token.get("refresh_token"):
        return None
    return token


def save_token(guild_id: object, token: dict[str, Any]) -> None:
    path = token_path(guild_id)
    make_private_dir(path.parent)
    tmp = path.with_suffix(".tmp")
    with open_private(tmp, "w") as f:
        json.dump(token, f)
    os.replace(tmp, path)


def is_connected(guild_id: object) -> bool:
    """The server has its Google app and a connected account (no API call)."""
    return app_configured(app_settings(guild_id)) and stored_token(guild_id) is not None


# --- OAuth ----------------------------------------------------------------------


def authorize_url(settings: Settings, redirect_uri: str, state: str) -> str:
    """Google's consent page for the server's app, back to *redirect_uri*.

    ``access_type=offline`` and ``prompt=consent`` so Google gives a refresh
    token each time, even to an account that already allowed the app.
    """
    params = {
        "client_id": _setting(settings, "youtubeClientId"),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{url_or_default(settings, 'googleAuthUrl', GOOGLE_AUTH)}?{urlencode(params)}"


async def _token_request(settings: Settings, form: dict[str, str]) -> dict[str, Any]:
    """POST *form* to Google's token endpoint with the app's credentials (in the body)."""
    session = await http_client.session()
    form = {
        **form,
        "client_id": _setting(settings, "youtubeClientId"),
        "client_secret": _setting(settings, "youtubeClientSecret"),
    }
    token_url = url_or_default(settings, "googleTokenUrl", GOOGLE_TOKEN)
    try:
        async with session.post(token_url, data=form) as response:
            data = await response.json(content_type=None)
            status = response.status
    except (TimeoutError, ClientError, ValueError) as e:
        raise YoutubeError(f"jeton Google : {type(e).__name__}", status=0) from e
    if not isinstance(data, dict):
        raise YoutubeError("jeton Google : réponse inattendue", status=status)
    if status != 200 or not data.get("access_token"):
        error = str(data.get("error") or "")
        if error in {"invalid_grant", "invalid_client", "unauthorized_client"}:
            # The two others are about the app's credentials, not the account.
            raise YoutubeNotConnected(ended=error == "invalid_grant")
        raise YoutubeError(f"jeton Google refusé ({error or status})", status=status)
    return data


def _with_expiry(data: dict[str, Any]) -> dict[str, Any]:
    expires_in = data.get("expires_in")
    lifetime = int(expires_in) if isinstance(expires_in, int | float | str) else 3600
    return {**data, "expires_at": int(time.time()) + lifetime}


async def exchange_code(settings: Settings, code: str, redirect_uri: str) -> dict[str, Any]:
    """Trade the consent's *code* for the account's tokens (to :func:`save_token`)."""
    data = await _token_request(
        settings,
        {"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri},
    )
    if not data.get("refresh_token"):
        raise YoutubeError("Google n'a pas donné de jeton de renouvellement", status=200)
    return _with_expiry(data)


# --- The account ------------------------------------------------------------------


class YoutubeAccount:
    """The server's connected account, through the YouTube Data API."""

    def __init__(self, guild_id: object, settings: Settings | None = None) -> None:
        self.guild_id = str(guild_id)
        self.settings = settings if settings is not None else app_settings(guild_id)
        if not app_configured(self.settings):
            raise YoutubeNotConnected()

    async def _access_token(self, *, force: bool = False) -> str:
        token = stored_token(self.guild_id)
        if token is None:
            raise YoutubeNotConnected()
        expires_at = token.get("expires_at")
        fresh = isinstance(expires_at, int | float) and expires_at - _EXPIRY_MARGIN > time.time()
        if fresh and not force and token.get("access_token"):
            return str(token["access_token"])
        data = await _token_request(
            self.settings,
            {"grant_type": "refresh_token", "refresh_token": str(token["refresh_token"])},
        )
        # Google keeps the refresh token; it only sends a new one when it changes it.
        token = {**token, **_with_expiry(data)}
        save_token(self.guild_id, token)
        return str(token["access_token"])

    async def _call(
        self,
        method: str,
        endpoint: str,
        params: dict[str, str | int],
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        base = url_or_default(self.settings, "youtubeApiUrl", YOUTUBE_API).rstrip("/")
        url = f"{base}/{endpoint}"
        session = await http_client.session()
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {await self._access_token(force=attempt > 0)}"}
            try:
                async with session.request(
                    method, url, params=params, json=body, headers=headers
                ) as response:
                    status = response.status
                    text = await response.text()
            except (TimeoutError, ClientError) as e:
                raise YoutubeError(f"{endpoint} : {type(e).__name__}", status=0) from e
            if status == 401 and attempt == 0:
                continue  # the access token was refused: once more with a new one
            try:
                data: Any = json.loads(text) if text.strip() else {}
            except ValueError:
                data = {}  # a proxy's HTML error page
            if 200 <= status < 300:
                return data if isinstance(data, dict) else {}
            error = data.get("error") if isinstance(data, dict) else None
            errors = (error or {}).get("errors") if isinstance(error, dict) else None
            reason = str((errors or [{}])[0].get("reason") or "") if errors else ""
            if status == 401:
                raise YoutubeNotConnected()
            raise YoutubeError(
                f"{method} {endpoint} : HTTP {status} {reason}".strip(),
                status=status,
                reason=reason,
            )
        raise YoutubeNotConnected()  # pragma: no cover - the loop returns or raises

    async def channel(self) -> tuple[str, str]:
        """The account's channel: ``(id, title)`` (1 unit)."""
        data = await self._call("GET", "channels", {"part": "snippet", "mine": "true"})
        items = data.get("items") or []
        if not items:
            raise YoutubeError(
                "ce compte Google n'a pas de chaîne YouTube : crée-la, puis reconnecte-le",
                status=404,
                reason="channelNotFound",
            )
        return str(items[0]["id"]), str(items[0].get("snippet", {}).get("title") or "")

    async def create_playlist(self, title: str, description: str, privacy: str) -> str:
        """A new playlist on the account (50 units)."""
        data = await self._call(
            "POST",
            "playlists",
            {"part": "snippet,status"},
            {
                "snippet": {"title": title[:150], "description": description[:5000]},
                "status": {"privacyStatus": privacy},
            },
        )
        return str(data["id"])

    async def playlist_items(self, playlist_id: str) -> list[tuple[str, str, str]]:
        """``(item id, video id, when it was added)`` of each entry, in order (1 unit per 50)."""
        items: list[tuple[str, str, str]] = []
        page = ""
        while True:
            params: dict[str, str | int] = {
                "part": "contentDetails,snippet",
                "playlistId": playlist_id,
                "maxResults": 50,
            }
            if page:
                params["pageToken"] = page
            data = await self._call("GET", "playlistItems", params)
            for item in data.get("items") or []:
                video = (item.get("contentDetails") or {}).get("videoId")
                if item.get("id") and video:
                    added_at = (item.get("snippet") or {}).get("publishedAt")
                    items.append((str(item["id"]), str(video), str(added_at or "")))
            page = str(data.get("nextPageToken") or "")
            if not page:
                return items

    async def videos(self, video_ids: list[str]) -> list[dict[str, Any]]:
        """What YouTube says of each video; a deleted one is missing (1 unit per 50)."""
        found: list[dict[str, Any]] = []
        for start in range(0, len(video_ids), 50):
            data = await self._call(
                "GET",
                "videos",
                {
                    "part": "snippet,contentDetails,status",
                    "id": ",".join(video_ids[start : start + 50]),
                    "maxResults": 50,
                },
            )
            found += [v for v in data.get("items") or [] if isinstance(v, dict) and v.get("id")]
        return found

    async def insert_item(self, playlist_id: str, video_id: str) -> None:
        """Append *video_id* to the playlist (50 units)."""
        await self._call(
            "POST",
            "playlistItems",
            {"part": "snippet"},
            {
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        )

    async def delete_item(self, item_id: str) -> None:
        """Remove one entry of a playlist (50 units)."""
        await self._call("DELETE", "playlistItems", {"id": item_id})


async def account_summary(guild_id: object) -> dict[str, str] | None:
    """``{id, title}`` of the connected account's channel, or ``None``."""
    try:
        channel_id, title = await YoutubeAccount(guild_id).channel()
    except Exception as e:
        logger.warning("Failed to read the YouTube channel of %s: %s", guild_id, e)
        return None
    return {"id": channel_id, "title": title}


# --- YouTube Music search ------------------------------------------------------------

# One worker, one client: ytmusicapi isn't thread-safe, and the searches are few.
_SEARCH_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ytmusic")
_search_client: Any = None


def _blocking_search(query: str, search_filter: str, limit: int) -> list[dict[str, Any]]:
    global _search_client
    if _search_client is None:
        from ytmusicapi import YTMusic  # imported on first use: it is slow to import

        _search_client = YTMusic(language="fr", location="FR")
    results = _search_client.search(query, filter=search_filter, limit=limit)
    return [r for r in results if isinstance(r, dict) and r.get("videoId")]


async def _off_loop[T](func: Callable[[], T]) -> T:
    loop = asyncio.get_running_loop()
    return await asyncio.wait_for(
        loop.run_in_executor(_SEARCH_EXECUTOR, func), timeout=SEARCH_TIMEOUT
    )


async def search_music(query: str, search_filter: str, limit: int = 8) -> list[dict[str, Any]]:
    """YouTube Music's results for *query*: ``"songs"`` (catalogue tracks) or ``"videos"``."""
    try:
        return await _off_loop(lambda: _blocking_search(query, search_filter, limit))
    except TimeoutError as e:
        raise YoutubeError("recherche YouTube Music trop longue", status=0) from e
    except YoutubeError:
        raise
    except Exception as e:  # ytmusicapi raises bare Exception and requests' errors
        raise YoutubeError(f"recherche YouTube Music : {type(e).__name__}", status=0) from e


__all__ = [
    "CALLBACK_PATH",
    "SCOPE",
    "TOKEN_DIR",
    "YoutubeAccount",
    "YoutubeError",
    "YoutubeNotConnected",
    "account_summary",
    "app_configured",
    "app_settings",
    "authorize_url",
    "exchange_code",
    "is_connected",
    "save_token",
    "search_music",
    "stored_token",
    "token_path",
]
