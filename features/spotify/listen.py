"""Where to listen to the server's playlist: each of its copies that isn't private.

Shared by the recap message (``extensions/spotify``) and the public "Écouter"
page (``src/webui/routes/public.py``), so both give the same links.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from features.spotify.mirror_targets import DEEZER, SERVICES, YOUTUBE, playlist_link
from features.spotify.repository import SpotifyRepository
from features.spotify.songs import SPOTIFY, targets_on

# Setting that turns each copy on.
ENABLED_BY = {YOUTUBE: "mirrorYoutube", DEEZER: "mirrorDeezer"}
# How the page and the recap name each copy: YouTube's is opened in YouTube Music.
LISTEN_NAMES = {YOUTUBE: "YouTube Music", DEEZER: "Deezer"}


def spotify_playlist_link(playlist_id: object) -> str:
    """The listening link of a Spotify playlist, from its id; ``""`` without one."""
    text = str(playlist_id or "").strip()
    return f"https://open.spotify.com/playlist/{text}" if text else ""


def youtube_playlist_link(playlist_id: str) -> str:
    """The same YouTube copy, for those who don't use YouTube Music."""
    return f"https://www.youtube.com/playlist?list={playlist_id}"


def mirrored_services(settings: dict[str, Any]) -> list[str]:
    """The services the server copies its playlist to."""
    return [service for service in SERVICES if settings.get(ENABLED_BY[service]) is True]


def listed_publicly(service: str, settings: dict[str, Any]) -> bool:
    """Whether the copy's link may be given to members (it isn't private)."""
    if service == YOUTUBE:
        return settings.get("youtubePrivacy", "unlisted") != "private"
    return settings.get("deezerPublic", True) is not False


async def public_copies(repo: SpotifyRepository, settings: dict[str, Any]) -> dict[str, str]:
    """The copies whose link may be shared, by service: the playlist's id on it."""
    copies = {}
    for service in mirrored_services(settings):
        if not listed_publicly(service, settings):
            continue
        state = await repo.mirror_state(service) or {}
        if state.get("playlist_id"):
            copies[service] = str(state["playlist_id"])
    return copies


@dataclass(frozen=True)
class ListenLink:
    """One place to listen: *tracks* of the playlist's *total* are in it.

    *other_url* is a second way in, on the same service (YouTube without Music).
    """

    service: str
    name: str
    url: str
    tracks: int
    total: int
    other_url: str | None = None


async def listen_links(guild_id: str, settings: dict[str, Any]) -> list[ListenLink]:
    """Spotify first, then each copy that may be shared. Raises ``DatabaseError``."""
    repo = SpotifyRepository(guild_id)
    playlist = await repo.find_playlist_items({})
    total = len(playlist)
    links = []
    spotify = spotify_playlist_link(settings.get("spotifyPlaylistId"))
    if spotify:
        found = await _found(repo, SPOTIFY, playlist)
        links.append(ListenLink(SPOTIFY, "Spotify", spotify, found, total))
    for service, playlist_id in (await public_copies(repo, settings)).items():
        found = await _found(repo, service, playlist)
        links.append(
            ListenLink(
                service,
                LISTEN_NAMES[service],
                playlist_link(service, playlist_id),
                found,
                total,
                youtube_playlist_link(playlist_id) if service == YOUTUBE else None,
            )
        )
    return links


async def _found(repo: SpotifyRepository, service: str, playlist: Iterable[str]) -> int:
    """How many songs of *playlist* are on *service*."""
    targets = targets_on(service, playlist, await repo.mirror_matches(service))
    return sum(1 for target in targets.values() if target)


def as_payload(links: list[ListenLink]) -> list[dict[str, Any]]:
    return [asdict(link) for link in links]


__all__ = [
    "ENABLED_BY",
    "LISTEN_NAMES",
    "ListenLink",
    "as_payload",
    "listed_publicly",
    "listen_links",
    "mirrored_services",
    "public_copies",
    "spotify_playlist_link",
    "youtube_playlist_link",
]
