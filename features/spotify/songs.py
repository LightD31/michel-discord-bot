"""A song of the server's playlist, whatever service it came from. No Discord, no I/O.

The playlist is the ``playlistItemsFull`` collection: Spotify, YouTube and
Deezer each hold a copy of it. A song's ``_id`` names where it was found:

- a Spotify track id, for a song Spotify has (every song before 2026-12-19);
- ``yt-<video>`` or ``dz-<track>``, for one found on YouTube or Deezer only.

A song's id on a service is the one in its ``_id`` (:func:`native_target`), or
its match in ``mirror_tracks``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from features.spotify.attribution import ADDED_ON, is_discord_id
from features.spotify.stats import parse_timestamp

SPOTIFY = "spotify"
YOUTUBE = "youtube"
DEEZER = "deezer"
SERVICE_NAMES = {SPOTIFY: "Spotify", YOUTUBE: "YouTube", DEEZER: "Deezer"}

_PREFIXES = {YOUTUBE: "yt-", DEEZER: "dz-"}
_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]+")


def song_id_from(service: str, target_id: str) -> str:
    """The ``_id`` of a song found on *service* only."""
    return _PREFIXES.get(service, "") + target_id


def native_target(service: str, song_id: str) -> str | None:
    """The song's id on *service* when its ``_id`` says it, else ``None``."""
    if service == SPOTIFY:
        return song_id if _SPOTIFY_ID.fullmatch(song_id) else None
    prefix = _PREFIXES.get(service)
    if prefix and song_id.startswith(prefix):
        return song_id.removeprefix(prefix)
    return None


def targets_on(
    service: str, song_ids: Iterable[str], matches: Mapping[str, Mapping[str, Any]]
) -> dict[str, str | None]:
    """Each song's id on *service*; ``None`` while it has none there."""
    return {
        song_id: native_target(service, song_id)
        or (matches.get(song_id) or {}).get("target_id")
        or None
        for song_id in song_ids
    }


def added_time(song: Mapping[str, Any]) -> datetime:
    """When *song* joined the playlist (stored as a date or as Spotify's text)."""
    return parse_timestamp(song.get("added_at")) or datetime.fromtimestamp(0, UTC)


def in_order(songs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The playlist's order: oldest first."""
    return sorted(songs, key=lambda song: (added_time(song), str(song.get("_id"))))


def credit(added_by: object) -> str:
    """Who added a song, for a message: a mention, or the service it was added on."""
    who = str(added_by or "")
    if is_discord_id(who):
        return f"<@{who}>"
    if who in ADDED_ON:
        return f"quelqu'un sur {ADDED_ON[who]}"
    return "quelqu'un"


__all__ = [
    "DEEZER",
    "SERVICE_NAMES",
    "SPOTIFY",
    "YOUTUBE",
    "added_time",
    "credit",
    "in_order",
    "native_target",
    "song_id_from",
    "targets_on",
]
