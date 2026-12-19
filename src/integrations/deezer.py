"""Deezer, on the account of a server's ``arl`` cookie. No Discord imports.

Deezer gives no new developer applications, so a server's copy of its
playlist is written the way Deezer's own web player does: through its
gateway (``moduleSpotify.deezerGatewayUrl``), logged in by the ``arl`` cookie
of the account that owns the copy (``deezerArl``, a module secret bound to that
URL). It isn't a public API: Deezer can change it, and its terms don't provide
for it. The server's admins chose it knowing that.

Finding a track needs no account: Deezer's public API
(``moduleSpotify.deezerApiUrl``) looks a track up by its ISRC, and searches by
artist and title for the rest.

A :class:`DeezerSession` has its own cookies (the ``arl``, and the session
Deezer opens with it), so one server's never reach another's requests: the
shared aiohttp session's cookie jar is the whole bot's. It lives for one run.
"""

from __future__ import annotations

import re
from types import TracebackType
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout, CookieJar
from yarl import URL

from src.core import logging as logutil
from src.core.default_urls import DEEZER_API, DEEZER_GATEWAY, url_or_default
from src.core.errors import IntegrationError, NotConnected, register_expected_failure
from src.core.http import fetch

logger = logutil.init_logger(__name__)

Settings = dict[str, Any]

_TIMEOUT = ClientTimeout(total=30)
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_ISRC = re.compile(r"[A-Z]{2}[A-Z0-9]{3}\d{7}")
# Deezer's playlist visibility codes.
PUBLIC, PRIVATE = 0, 1


class DeezerNotConnected(NotConnected):
    """No ``arl``, or Deezer doesn't recognise it any more (logged out, expired)."""

    def __init__(self, *, ended: bool = False) -> None:
        super().__init__("Deezer", ended=ended)


class DeezerError(IntegrationError):
    """Deezer refused a call or answered something unexpected."""


class DeezerPlaylistGone(DeezerError):
    """The playlist doesn't exist (any more) on the account."""


def _is_outage(error: BaseException) -> bool:
    return isinstance(error, DeezerError) and "GATEWAY_ERROR" in str(error)


register_expected_failure(_is_outage)


def arl(settings: Settings) -> str:
    return str(settings.get("deezerArl") or "").strip()


def gateway_url(settings: Settings) -> str:
    return url_or_default(settings, "deezerGatewayUrl", DEEZER_GATEWAY)


def api_url(settings: Settings) -> str:
    """Deezer's public API, without a trailing slash."""
    return url_or_default(settings, "deezerApiUrl", DEEZER_API).rstrip("/")


def configured(settings: Settings) -> bool:
    return bool(arl(settings))


class DeezerSession:
    """The account of an ``arl``, logged in for one run: ``async with DeezerSession(...)``."""

    def __init__(self, gateway: str, arl_cookie: str) -> None:
        self._gateway = gateway
        self._arl = arl_cookie
        self._http: ClientSession | None = None
        self._api_token = ""
        self.user_id = ""
        self.user_name = ""

    async def __aenter__(self) -> DeezerSession:
        # ``unsafe``: a gateway reached by IP address (a test server) keeps its cookies too.
        self._http = ClientSession(
            timeout=_TIMEOUT,
            cookie_jar=CookieJar(unsafe=True),
            headers={"User-Agent": _USER_AGENT},
        )
        self._http.cookie_jar.update_cookies({"arl": self._arl}, URL(self._gateway))
        try:
            await self._login()
        except BaseException:
            await self._http.close()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._http is not None:
            await self._http.close()

    async def _post(self, method: str, args: dict[str, Any]) -> dict[str, Any]:
        assert self._http is not None, "DeezerSession used outside 'async with'"
        params = {
            "method": method,
            "input": "3",
            "api_version": "1.0",
            "api_token": self._api_token,
        }
        try:
            async with self._http.post(self._gateway, params=params, json=args) as response:
                if response.status != 200:
                    raise DeezerError(f"{method} : HTTP {response.status}")
                data = await response.json(content_type=None)
        except (TimeoutError, ClientError) as e:
            raise DeezerError(f"{method} : {type(e).__name__}") from e
        if not isinstance(data, dict):
            raise DeezerError(f"{method} : réponse inattendue")
        return data

    async def _call(self, method: str, args: dict[str, Any]) -> Any:
        data = await self._post(method, args)
        error = data.get("error")
        if error and "VALID_TOKEN_REQUIRED" in error:
            await self._login()  # the session's token expired: once more with a new one
            data = await self._post(method, args)
            error = data.get("error")
        if error:
            codes = ", ".join(error) if isinstance(error, dict) else str(error)
            if isinstance(error, dict) and "DATA_ERROR" in error:
                raise DeezerPlaylistGone(f"{method} : {codes}")
            raise DeezerError(f"{method} : {codes}")
        return data.get("results")

    async def _login(self) -> None:
        self._api_token = ""
        data = await self._post("deezer.getUserData", {})
        results = data.get("results") or {}
        user = results.get("USER")
        if data.get("error") or not isinstance(user, dict):
            # An outage, not an answer about the arl: that one is a USER_ID of 0.
            raise DeezerError(f"deezer.getUserData : {data.get('error') or 'réponse inattendue'}")
        if not user.get("USER_ID"):
            raise DeezerNotConnected(ended=True)
        self._api_token = str(results.get("checkForm") or "")
        self.user_id = str(user["USER_ID"])
        self.user_name = str(user.get("BLOG_NAME") or self.user_id)

    async def create_playlist(self, title: str, description: str, *, public: bool) -> str:
        result = await self._call(
            "playlist.create",
            {
                "title": title[:100],
                "description": description[:500],
                "status": PUBLIC if public else PRIVATE,
                "songs": [],
            },
        )
        if not result:
            raise DeezerError("playlist.create : pas d'identifiant")
        return str(result)

    async def playlist_songs(self, playlist_id: str) -> list[tuple[str, int]]:
        """The playlist's tracks, in order, with when each was added (epoch, 0: unknown)."""
        result = await self._call("playlist.getSongs", {"PLAYLIST_ID": playlist_id, "nb": -1})
        songs = (result or {}).get("data") or []
        return [
            (
                str(song["SNG_ID"]),
                int(added) if (added := str(song.get("DATE_ADD"))).isdigit() else 0,
            )
            for song in songs
            if song.get("SNG_ID")
        ]

    async def add_songs(self, playlist_id: str, song_ids: list[str]) -> None:
        await self._call(
            "playlist.addSongs",
            {"playlist_id": playlist_id, "songs": [[s, 0] for s in song_ids], "offset": -1},
        )

    async def delete_songs(self, playlist_id: str, song_ids: list[str]) -> None:
        await self._call(
            "playlist.deleteSongs",
            {"playlist_id": playlist_id, "songs": [[s, 0] for s in song_ids]},
        )


async def track_by_isrc(api: str, isrc: str) -> dict[str, Any] | None:
    """The track Deezer files under *isrc*, ``None`` when there is none (public API)."""
    isrc = isrc.strip().upper()
    if not _ISRC.fullmatch(isrc):
        return None
    data = await fetch(f"{api}/track/isrc:{isrc}", return_type="json")
    if not isinstance(data, dict) or data.get("error") or not data.get("id"):
        return None
    if data.get("readable") is False:
        return None  # not playable here
    return data


async def track(api: str, track_id: str) -> dict[str, Any] | None:
    """One track of the catalogue; ``None`` when it has none by that id (public API)."""
    if not track_id.isdigit():
        return None  # a member's own upload has a negative id
    data = await fetch(f"{api}/track/{track_id}", return_type="json")
    if not isinstance(data, dict) or data.get("error") or not data.get("id"):
        return None
    return data


async def search_tracks(api: str, artist: str, title: str, limit: int = 10) -> list[dict[str, Any]]:
    """Deezer's tracks for *artist* and *title* (public API), best first."""

    def quoted(text: str) -> str:
        return '"' + text.replace('"', " ").strip() + '"'

    # The strict query finds nothing now and then where the plain one finds the track.
    queries = [f"artist:{quoted(artist)} track:{quoted(title)}"] if artist else []
    queries.append(f"{artist} {title}".strip())
    for query in queries:
        data = await fetch(f"{api}/search", return_type="json", params={"q": query, "limit": limit})
        rows = data.get("data") if isinstance(data, dict) else None
        found = [row for row in rows or [] if isinstance(row, dict) and row.get("readable", True)]
        if found:
            return found
    return []


__all__ = [
    "PRIVATE",
    "PUBLIC",
    "DeezerError",
    "DeezerNotConnected",
    "DeezerPlaylistGone",
    "DeezerSession",
    "api_url",
    "arl",
    "configured",
    "gateway_url",
    "search_tracks",
    "track",
    "track_by_isrc",
]
