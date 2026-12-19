"""The songs of the server's playlist. No Discord, no I/O.

The playlist is the ``playlistItemsFull`` collection: Spotify, YouTube and
Deezer each hold a copy of it. Songs come from Spotify only (its app, or the
bot's commands), so a song's ``_id`` is its Spotify track id. Its id on YouTube
or Deezer is its match in ``mirror_tracks``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from features.spotify.attribution import is_discord_id
from features.spotify.stats import parse_timestamp

SPOTIFY = "spotify"
YOUTUBE = "youtube"
DEEZER = "deezer"
SERVICE_NAMES = {SPOTIFY: "Spotify", YOUTUBE: "YouTube", DEEZER: "Deezer"}


def targets_on(
    service: str, song_ids: Iterable[str], matches: Mapping[str, Mapping[str, Any]]
) -> dict[str, str | None]:
    """Each song's id on *service*; ``None`` while it has none there."""
    if service == SPOTIFY:
        return {song_id: song_id for song_id in song_ids}
    return {song_id: (matches.get(song_id) or {}).get("target_id") or None for song_id in song_ids}


def added_time(song: Mapping[str, Any]) -> datetime:
    """When *song* joined the playlist (stored as a date or as Spotify's text)."""
    return parse_timestamp(song.get("added_at")) or datetime.fromtimestamp(0, UTC)


def in_order(songs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The playlist's order: oldest first."""
    return sorted(songs, key=lambda song: (added_time(song), str(song.get("_id"))))


def credit(added_by: object) -> str:
    """Who added a song, for a message: a mention, or "quelqu'un"."""
    who = str(added_by or "")
    return f"<@{who}>" if is_discord_id(who) else "quelqu'un"


__all__ = [
    "DEEZER",
    "SERVICE_NAMES",
    "SPOTIFY",
    "YOUTUBE",
    "added_time",
    "credit",
    "in_order",
    "targets_on",
]
