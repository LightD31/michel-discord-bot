"""The playlist's copies on YouTube and Deezer (``features/spotify/mirror.py``).

Spotify's is kept by ``playlist.py``, every minute.
"""

from dataclasses import replace
from typing import Any

from interactions import IntervalTrigger, Task

from features.links import shorten_keyed
from features.spotify.listen import (
    LISTEN_NAMES,
    listed_publicly,
    mirrored_services,
    public_copies,
)
from features.spotify.mirror import (
    MirrorReport,
    MirrorTrack,
    QuotaExceeded,
    sync_mirror,
)
from features.spotify.mirror_targets import (
    DEEZER,
    SERVICE_NAMES,
    SERVICES,
    YOUTUBE,
    DeezerTarget,
    YoutubeTarget,
    playlist_link,
)
from features.spotify.songs import in_order
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.errors import NotConnected
from src.core.logging import log_failure
from src.integrations import deezer
from src.integrations.spotify import SPOTIFY_UNAVAILABLE
from src.integrations.youtube_playlists import YoutubeAccount

from ._base import SpotifyBase
from ._common import (
    SERVERS,
    SPOTIFY,
    ServerData,
    playlist_url,
)
from .account import send_copy_login_ended

logger = logutil.init_logger(__name__)

FALLBACK_TITLE = "Playlist du serveur"


class MirrorMixin(SpotifyBase):
    """Keeps each enabled copy in line with the playlist."""

    @Task.create(IntervalTrigger(minutes=10))
    async def mirror_playlists(self):
        for server in SERVERS.values():
            settings = SPOTIFY.get(server.guild_id)
            services = mirrored_services(settings)
            if not services:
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
            if e.ended:
                await self._tell_login_ended(server, service)
            return
        except Exception as e:
            log_failure(logger, "Copie %s du serveur %s : %s", name, server.guild_id, e)
            await self._record_error(server, service, str(e) or type(e).__name__)
            return
        # A skipped YouTube run didn't ask Google anything; Deezer logs in at each run.
        if report is not None and (service == DEEZER or not report.skipped):
            await self._login_works(server, service)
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

    async def _tell_login_ended(self, server: ServerData, service: str) -> None:
        try:
            await send_copy_login_ended(self.bot, server, service)
        except Exception as e:
            log_failure(logger, "Fin de connexion %s non annoncée : %s", service, e)

    async def _login_works(self, server: ServerData, service: str) -> None:
        try:
            await server.repo.clear_mirror_login_ended(service)
        except Exception as e:
            log_failure(logger, "État de connexion %s non enregistré : %s", service, e)

    async def _record_error(self, server: ServerData, service: str, message: str) -> None:
        try:
            await server.repo.record_mirror_error(service, message, clock.now())
        except Exception as e:
            log_failure(logger, "Erreur de copie %s non enregistrée : %s", service, e)

    async def mirror_once(
        self, server: ServerData, settings: dict[str, Any], service: str
    ) -> MirrorReport | None:
        """One run of the copy on *service*; ``None`` while the playlist is empty."""
        items = await server.repo.find_playlist_items({})
        tracks = [MirrorTrack.from_playlist_item(song) for song in in_order(items.values())]
        if not tracks:
            # Not read from Spotify yet: an empty copy would remove everything.
            return None

        async def title() -> str:
            if not server.playlist_id or not server.connected:
                return FALLBACK_TITLE
            try:
                data = await server.spotify.playlist(server.playlist_id, fields="name")
            except SPOTIFY_UNAVAILABLE as e:
                logger.warning("Nom de la playlist Spotify illisible : %s", e)
                return FALLBACK_TITLE
            return str((data or {}).get("name") or FALLBACK_TITLE)

        async def fill_isrc(track: MirrorTrack) -> MirrorTrack:
            if not server.connected:
                return track
            try:
                data = await server.spotify.track(track.spotify_id)
            except SPOTIFY_UNAVAILABLE as e:
                logger.debug("ISRC de %s illisible : %s", track.spotify_id, e)
                return track
            isrc = ((data or {}).get("external_ids") or {}).get("isrc")
            if not isrc:
                return track
            await server.repo.set_playlist_isrc(track.spotify_id, str(isrc).upper())
            return replace(track, isrc=str(isrc).upper())

        spotify = playlist_url(server.playlist_id)
        description = "La playlist du serveur, tenue à jour par son bot." + (
            f" Sur Spotify : {spotify}" if spotify else ""
        )
        if service == YOUTUBE:
            youtube = YoutubeTarget(
                YoutubeAccount(server.guild_id, settings),
                str(settings.get("youtubePrivacy") or "unlisted"),
                clock.now,
            )
            return await sync_mirror(
                server.repo,
                youtube,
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
            copy = DeezerTarget(
                session,
                deezer.api_url(settings),
                public=settings.get("deezerPublic", True) is not False,
            )
            return await sync_mirror(
                server.repo,
                copy,
                tracks,
                now=clock.now(),
                title=title,
                description=description,
                fill_isrc=fill_isrc,
            )

    async def mirror_links(self, server: ServerData) -> list[tuple[str, str]]:
        """``(YouTube Music, <short link>)`` for each copy members may open, for the recap."""
        copies = await public_copies(server.repo, SPOTIFY.get(server.guild_id))
        links = []
        for service, playlist_id in copies.items():
            label = LISTEN_NAMES[service]
            link = await shorten_keyed(
                f"spotify-{service}-{server.guild_id}",
                playlist_link(service, playlist_id),
                guild_id=server.guild_id,
                title=f"Playlist sur {label}",
                tags=["spotify"],
            )
            links.append((label, link))
        return links
