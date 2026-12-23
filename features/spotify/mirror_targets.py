"""The services the playlist is copied to, as :class:`~features.spotify.mirror.MirrorTarget`.

Each adapter turns its client's errors into the mirror's (``PlaylistGone``,
``QuotaExceeded``) and its search results into ``Candidate`` objects for
:func:`~features.spotify.mirror.pick_match`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Sequence
from datetime import datetime, timedelta
from typing import Any

import spotipy

from features.spotify.duplicates import plan_duplicate_removal
from features.spotify.mirror import (
    Candidate,
    MirrorTrack,
    PlaylistGone,
    PresentItem,
    QuotaExceeded,
    next_youtube_quota_reset,
    pick_match,
    score,
)
from features.spotify.songs import DEEZER, SERVICE_NAMES, SPOTIFY, YOUTUBE
from features.spotify.stats import parse_timestamp
from src.integrations import deezer
from src.integrations.youtube_playlists import YoutubeAccount, YoutubeError, search_music

# The copies a server turns on; Spotify's is its "Playlist Spotify" setting.
SERVICES = (YOUTUBE, DEEZER)

# Changes per run: 20 YouTube changes are 1,000 of the day's 10,000 units.
YOUTUBE_WRITES_PER_RUN = 20
DEEZER_WRITES_PER_RUN = 200
SPOTIFY_WRITES_PER_RUN = 200
# The country songs are searched and looked up in (``extensions/spotify/_common.py``).
SPOTIFY_MARKET = "FR"
# How many tracks Spotify takes per call.
_SPOTIFY_PAGE = 100
# YouTube's short-term limit on writes: wait that long rather than retry at once.
_RATE_LIMIT_PAUSE = timedelta(hours=1)

_YOUTUBE_OFFICIAL = {"MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV"}


def playlist_link(service: str, playlist_id: str) -> str:
    """Where members listen to the copy: YouTube Music's page, or Deezer's."""
    if service == YOUTUBE:
        return f"https://music.youtube.com/playlist?list={playlist_id}"
    return f"https://www.deezer.com/playlist/{playlist_id}"


def track_link(service: str, target_id: str) -> str:
    """Where an admin listens to a candidate before choosing it."""
    if service == YOUTUBE:
        return f"https://music.youtube.com/watch?v={target_id}"
    return f"https://www.deezer.com/track/{target_id}"


def ranked(
    track: MirrorTrack, candidates: Sequence[Candidate]
) -> list[tuple[Candidate, int | None]]:
    """*candidates* best first, as :func:`pick_match` would see them; rejected ones last."""
    seen: set[str] = set()
    unique = []
    for candidate in candidates:
        if candidate.target_id and candidate.target_id not in seen:
            seen.add(candidate.target_id)
            unique.append(candidate)
    scored = [(c, score(track, c)) for c in unique]
    return sorted(scored, key=lambda pair: (pair[1] is None, -(pair[1] or 0)))


async def youtube_candidates(query: str) -> list[Candidate]:
    """YouTube Music's catalogue tracks, then videos, for *query*."""
    found: list[Candidate] = []
    for search_filter in ("songs", "videos"):
        found += [youtube_candidate(r) for r in await search_music(query, search_filter)]
    return found


async def deezer_candidates(api: str, query: str, isrc: str | None = None) -> list[Candidate]:
    """Deezer's track for *isrc* first, then its search results for *query*."""
    found: list[Candidate] = []
    if isrc:
        row = await deezer.track_by_isrc(api, isrc)
        if row is not None:
            found.append(deezer_candidate(row))
    found += [deezer_candidate(r) for r in await deezer.search_tracks(api, "", query)]
    return found


def search_title(name: str) -> str:
    """A Spotify title without its version: ``Song (feat. X) - 2011 Remaster`` → ``Song``."""
    title = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", name)
    title = re.split(r"\s[-–—]\s", title, maxsplit=1)[0]
    return " ".join(title.split()) or name


def search_query(track: MirrorTrack) -> str:
    artist = track.artists[0] if track.artists else ""
    return f"{artist} {search_title(track.name)}".strip()


# --- Spotify ----------------------------------------------------------------------


def with_playlist_id(row: dict[str, Any]) -> dict[str, Any]:
    """A playlist row whose track has the id the playlist holds, its French one in ``id_fr``.

    Asked for a country, Spotify answers with the release sold there: another id,
    and the playlist's in ``linked_from``. Searches only ever give the French one.
    """
    track = row.get("track") or {}
    linked = (track.get("linked_from") or {}).get("id")
    if not linked or linked == track.get("id"):
        return row
    return {**row, "track": {**track, "id": linked, "id_fr": track.get("id")}}


class SpotifyTarget:
    """The server's Spotify playlist, on its own account (``src/integrations/spotify.py``).

    *known* are the songs of the bot's playlist: the only ones whose second
    copies are cleaned up (:func:`plan_duplicate_removal`).
    """

    service = SPOTIFY
    max_writes = SPOTIFY_WRITES_PER_RUN

    def __init__(self, client: Any, known: Collection[str]) -> None:
        self._client = client
        self._known = known

    async def version(self, playlist_id: str) -> str | None:
        data = await self._client.playlist(playlist_id, fields="snapshot_id")
        return str(data["snapshot_id"])

    async def account(self) -> tuple[str, str]:
        return "", ""  # the playlist is a setting: whose it is doesn't matter

    async def create_playlist(self, title: str, description: str) -> str:
        raise NotImplementedError("the Spotify playlist is a setting")

    async def list_items(self, playlist_id: str) -> list[PresentItem]:
        """The playlist's tracks; second copies are collapsed into the first on the way.

        Spotify keeps a track added twice twice, and removes every copy at once:
        it goes back where the first one was. Local files and episodes are left out.
        """
        page = await self._client.playlist_tracks(
            playlist_id=playlist_id, limit=_SPOTIFY_PAGE, offset=0, market=SPOTIFY_MARKET
        )
        rows = list(page["items"])
        while page["next"]:
            page = await self._client.next(page)
            rows.extend(page["items"])
        rows = [with_playlist_id(row) for row in rows]
        ids = [(row.get("track") or {}).get("id") for row in rows]
        for twice, position in plan_duplicate_removal(ids, self._known):
            await self._client.playlist_remove_all_occurrences_of_items(playlist_id, [twice])
            await self._client.playlist_add_items(playlist_id, [twice], position=position)
        items: dict[str, PresentItem] = {}
        for track_id, row in zip(ids, rows, strict=True):
            if track_id and (row["track"].get("type") or "track") == "track":
                added_at = parse_timestamp(row.get("added_at"))
                items.setdefault(track_id, PresentItem(track_id, track_id, added_at, row))
        return list(items.values())

    async def find(self, track: MirrorTrack) -> str | None:
        return track.spotify_id

    async def add(self, playlist_id: str, target_ids: Sequence[str]) -> list[str]:
        refused: list[str] = []
        for start in range(0, len(target_ids), _SPOTIFY_PAGE):
            chunk = list(target_ids[start : start + _SPOTIFY_PAGE])
            try:
                await self._client.playlist_add_items(playlist_id, chunk)
            except spotipy.SpotifyException as e:
                if e.http_status != 400:
                    raise
                # One unknown track refuses the whole call: find which.
                for track_id in chunk:
                    try:
                        await self._client.playlist_add_items(playlist_id, [track_id])
                    except spotipy.SpotifyException as one:
                        if one.http_status != 400:
                            raise
                        refused.append(track_id)
        return refused

    async def remove(self, playlist_id: str, items: Sequence[PresentItem]) -> None:
        ids = list(dict.fromkeys(item.target_id for item in items))
        for start in range(0, len(ids), _SPOTIFY_PAGE):
            await self._client.playlist_remove_all_occurrences_of_items(
                playlist_id, ids[start : start + _SPOTIFY_PAGE]
            )


# --- YouTube ----------------------------------------------------------------------


def youtube_candidate(result: dict[str, Any]) -> Candidate:
    """A YouTube Music search result (ytmusicapi) as a candidate."""
    kind = result.get("videoType") or ""
    song = result.get("resultType") == "song" or kind == "MUSIC_VIDEO_TYPE_ATV"
    duration = result.get("duration_seconds")
    return Candidate(
        target_id=str(result.get("videoId") or ""),
        title=str(result.get("title") or ""),
        artists=tuple(
            str(a.get("name")) for a in result.get("artists") or [] if isinstance(a, dict)
        ),
        duration_s=int(duration) if isinstance(duration, int | float) else None,
        official=song or kind in _YOUTUBE_OFFICIAL,
        video=not song,
    )


class YoutubeTarget:
    """The server's YouTube account (``src/integrations/youtube_playlists.py``)."""

    service = YOUTUBE
    max_writes = YOUTUBE_WRITES_PER_RUN

    def __init__(self, account: YoutubeAccount, privacy: str, now: Callable[[], datetime]) -> None:
        self._account = account
        self._privacy = privacy
        self._now = now

    def _translated(self, error: YoutubeError) -> Exception:
        if error.quota:
            return QuotaExceeded(next_youtube_quota_reset(self._now()))
        if error.reason in {"rateLimitExceeded", "userRateLimitExceeded"}:
            return QuotaExceeded(self._now() + _RATE_LIMIT_PAUSE)
        if error.reason == "playlistNotFound":
            return PlaylistGone(str(error))
        return error

    async def version(self, playlist_id: str) -> str | None:
        return None

    async def account(self) -> tuple[str, str]:
        try:
            return await self._account.channel()
        except YoutubeError as e:
            raise self._translated(e) from e

    async def create_playlist(self, title: str, description: str) -> str:
        try:
            return await self._account.create_playlist(title, description, self._privacy)
        except YoutubeError as e:
            raise self._translated(e) from e

    async def list_items(self, playlist_id: str) -> list[PresentItem]:
        try:
            items = await self._account.playlist_items(playlist_id)
        except YoutubeError as e:
            if e.not_found:
                raise PlaylistGone(str(e)) from e
            raise self._translated(e) from e
        return [PresentItem(item_id, video_id) for item_id, video_id in items]

    async def find(self, track: MirrorTrack) -> str | None:
        query = search_query(track)
        for search_filter in ("songs", "videos"):
            results = await search_music(query, search_filter)
            found = pick_match(track, (youtube_candidate(r) for r in results))
            if found:
                return found
        return None

    async def add(self, playlist_id: str, target_ids: Sequence[str]) -> list[str]:
        refused: list[str] = []
        for video_id in target_ids:
            try:
                await self._account.insert_item(playlist_id, video_id)
            except YoutubeError as e:
                translated = self._translated(e)
                if translated is not e:
                    raise translated from e
                if e.status in {403, 404} and e.reason in {
                    "videoNotFound",
                    "forbidden",
                    "videoNotAvailable",
                }:
                    refused.append(video_id)  # removed or blocked since it was found
                    continue
                raise
        return refused

    async def remove(self, playlist_id: str, items: Sequence[PresentItem]) -> None:
        for item in items:
            try:
                await self._account.delete_item(item.item_id)
            except YoutubeError as e:
                if e.not_found:
                    continue  # already gone
                raise self._translated(e) from e


# --- Deezer -----------------------------------------------------------------------


def deezer_candidate(row: dict[str, Any]) -> Candidate:
    """A Deezer public API track as a candidate."""
    artist = row.get("artist") or {}
    names = [artist.get("name")] if isinstance(artist, dict) else []
    names += [c.get("name") for c in row.get("contributors") or [] if isinstance(c, dict)]
    duration = row.get("duration")
    return Candidate(
        target_id=str(row.get("id") or ""),
        title=str(row.get("title") or ""),
        artists=tuple(str(n) for n in names if n),
        duration_s=int(duration) if isinstance(duration, int | float) else None,
        official=True,
    )


class DeezerTarget:
    """The account of the server's ``arl`` (``src/integrations/deezer.py``)."""

    service = DEEZER
    max_writes = DEEZER_WRITES_PER_RUN

    def __init__(self, session: deezer.DeezerSession, api: str, *, public: bool) -> None:
        self._session = session
        self._api = api
        self._public = public

    async def version(self, playlist_id: str) -> str | None:
        return None

    async def account(self) -> tuple[str, str]:
        return self._session.user_id, self._session.user_name

    async def create_playlist(self, title: str, description: str) -> str:
        return await self._session.create_playlist(title, description, public=self._public)

    async def list_items(self, playlist_id: str) -> list[PresentItem]:
        try:
            ids = await self._session.playlist_song_ids(playlist_id)
        except deezer.DeezerPlaylistGone as e:
            raise PlaylistGone(str(e)) from e
        return [PresentItem(song_id, song_id) for song_id in ids]

    async def find(self, track: MirrorTrack) -> str | None:
        if track.isrc:
            row = await deezer.track_by_isrc(self._api, track.isrc)
            if row is not None:
                return str(row["id"])  # the same recording, whatever its title says
        artist = track.artists[0] if track.artists else ""
        rows = await deezer.search_tracks(self._api, artist, search_title(track.name))
        return pick_match(track, (deezer_candidate(r) for r in rows))

    async def add(self, playlist_id: str, target_ids: Sequence[str]) -> list[str]:
        try:
            await self._session.add_songs(playlist_id, list(target_ids))
        except deezer.DeezerPlaylistGone as e:
            raise PlaylistGone(str(e)) from e
        return []

    async def remove(self, playlist_id: str, items: Sequence[PresentItem]) -> None:
        # Deezer removes every copy of a track at once: a duplicate's removal takes
        # the one to keep too, and the next run adds it back.
        ids = list(dict.fromkeys(item.target_id for item in items))
        await self._session.delete_songs(playlist_id, ids)


__all__ = [
    "DEEZER",
    "SERVICES",
    "SERVICE_NAMES",
    "SPOTIFY",
    "YOUTUBE",
    "DeezerTarget",
    "SpotifyTarget",
    "YoutubeTarget",
    "deezer_candidate",
    "deezer_candidates",
    "playlist_link",
    "ranked",
    "track_link",
    "youtube_candidates",
    "search_query",
    "search_title",
    "youtube_candidate",
]
