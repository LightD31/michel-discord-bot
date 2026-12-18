"""Copies of the main playlist on YouTube and Deezer (``features/spotify/mirror.py``)."""

from dataclasses import replace
from datetime import datetime
from typing import Any

from interactions import IntervalTrigger, Task

from features.links import shorten_keyed
from features.spotify.mirror import MirrorReport, MirrorTrack, QuotaExceeded, sync_mirror
from features.spotify.mirror_targets import (
    DEEZER,
    SERVICE_NAMES,
    SERVICES,
    YOUTUBE,
    DeezerTarget,
    YoutubeTarget,
    playlist_link,
)
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.errors import NotConnected
from src.core.logging import log_failure
from src.integrations import deezer
from src.integrations.youtube_playlists import YoutubeAccount

from ._base import SpotifyBase
from ._common import SERVERS, SPOTIFY, SPOTIFY_ERRORS, ServerData, playlist_url

logger = logutil.init_logger(__name__)

# Setting that turns each copy on.
ENABLED_BY = {YOUTUBE: "mirrorYoutube", DEEZER: "mirrorDeezer"}
FALLBACK_TITLE = "Playlist du serveur"


def mirrored_services(settings: dict[str, Any]) -> list[str]:
    """The services the server copies its playlist to."""
    return [service for service in SERVICES if settings.get(ENABLED_BY[service]) is True]


def listed_publicly(service: str, settings: dict[str, Any]) -> bool:
    """Whether the copy's link may be given to members (it isn't private)."""
    if service == YOUTUBE:
        return settings.get("youtubePrivacy", "unlisted") != "private"
    return settings.get("deezerPublic", True) is not False


def _added_order(doc: dict[str, Any]) -> str:
    added = doc.get("added_at")
    return added.isoformat() if isinstance(added, datetime) else str(added or "")


class MirrorMixin(SpotifyBase):
    """Keeps each enabled copy in line with the Spotify playlist."""

    @Task.create(IntervalTrigger(minutes=10))
    async def mirror_playlists(self):
        for server in SERVERS.values():
            settings = SPOTIFY.get(server.guild_id)
            services = mirrored_services(settings)
            if not services or not server.connected or not server.playlist_id:
                continue
            with log_context.scope(guild_id=server.guild_id):
                for service in services:
                    await self._mirror_service(server, settings, service)

    async def _mirror_service(
        self, server: ServerData, settings: dict[str, Any], service: str
    ) -> None:
        name = SERVICE_NAMES[service]
        try:
            report = await self.mirror_once(server, settings, service)
        except QuotaExceeded as e:
            logger.info("Copie %s en pause jusqu'à %s (quota)", name, e.until.isoformat())
            await self._record_error(server, service, f"Quota épuisé : reprise le {e.until}.")
            return
        except NotConnected as e:
            logger.warning("Copie %s du serveur %s : %s", name, server.guild_id, e)
            await self._record_error(server, service, str(e))
            return
        except Exception as e:
            log_failure(logger, "Copie %s du serveur %s : %s", name, server.guild_id, e)
            await self._record_error(server, service, str(e) or type(e).__name__)
            return
        if report is not None and (report.created or report.added or report.removed):
            logger.info(
                "Copie %s : %s ajouté(s), %s retiré(s), %s trouvé(s), %s introuvable(s)%s",
                name,
                report.added,
                report.removed,
                report.matched,
                report.unmatched,
                " (playlist créée)" if report.created else "",
            )

    async def _record_error(self, server: ServerData, service: str, message: str) -> None:
        try:
            await server.repo.record_mirror_error(service, message, clock.now())
        except Exception as e:
            log_failure(logger, "Erreur de copie %s non enregistrée : %s", service, e)

    async def mirror_once(
        self, server: ServerData, settings: dict[str, Any], service: str
    ) -> MirrorReport | None:
        """One run of the copy on *service*; ``None`` while the playlist isn't read yet."""
        items = await server.repo.find_playlist_items({})
        tracks = [
            MirrorTrack.from_playlist_item(doc) for doc in sorted(items.values(), key=_added_order)
        ]
        if not tracks:
            # Not read from Spotify yet: an empty copy would remove everything.
            return None

        async def title() -> str:
            try:
                data = await server.spotify.playlist(server.playlist_id, fields="name")
            except SPOTIFY_ERRORS as e:
                logger.warning("Nom de la playlist Spotify illisible : %s", e)
                return FALLBACK_TITLE
            return str((data or {}).get("name") or FALLBACK_TITLE)

        async def fill_isrc(track: MirrorTrack) -> MirrorTrack:
            try:
                data = await server.spotify.track(track.spotify_id)
            except SPOTIFY_ERRORS as e:
                logger.debug("ISRC de %s illisible : %s", track.spotify_id, e)
                return track
            isrc = ((data or {}).get("external_ids") or {}).get("isrc")
            if not isrc:
                return track
            await server.repo.set_playlist_isrc(track.spotify_id, str(isrc).upper())
            return replace(track, isrc=str(isrc).upper())

        description = (
            f"Copie de la playlist Spotify {playlist_url(server.playlist_id)}, "
            "tenue à jour par le bot du serveur."
        )
        if service == YOUTUBE:
            target = YoutubeTarget(
                YoutubeAccount(server.guild_id, settings),
                str(settings.get("youtubePrivacy") or "unlisted"),
                clock.now,
            )
            return await sync_mirror(
                server.repo,
                target,
                tracks,
                now=clock.now(),
                title=title,
                description=description,
            )
        if not deezer.configured(settings):
            raise deezer.DeezerNotConnected()
        async with deezer.DeezerSession(
            deezer.gateway_url(settings), deezer.arl(settings)
        ) as session:
            return await sync_mirror(
                server.repo,
                DeezerTarget(
                    session,
                    deezer.api_url(settings),
                    public=settings.get("deezerPublic", True) is not False,
                ),
                tracks,
                now=clock.now(),
                title=title,
                description=description,
                fill_isrc=fill_isrc,
            )

    async def mirror_links(self, server: ServerData) -> list[str]:
        """``YouTube Music : <link>`` lines for the recap, for each listed copy."""
        settings = SPOTIFY.get(server.guild_id)
        lines = []
        for service in mirrored_services(settings):
            if not listed_publicly(service, settings):
                continue
            state = await server.repo.mirror_state(service) or {}
            playlist_id = state.get("playlist_id")
            if not playlist_id:
                continue
            label = "YouTube Music" if service == YOUTUBE else "Deezer"
            link = await shorten_keyed(
                f"spotify-{service}-{server.guild_id}",
                playlist_link(service, str(playlist_id)),
                guild_id=server.guild_id,
                title=f"Playlist sur {label}",
                tags=["spotify"],
            )
            lines.append(f"{label} : {link}")
        return lines
