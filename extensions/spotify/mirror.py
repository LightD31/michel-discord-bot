"""The playlist's copies on YouTube and Deezer (``features/spotify/mirror.py``).

Spotify's is kept by ``playlist.py``, every minute. What someone adds on a copy
joins the playlist here.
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
    PresentItem,
    QuotaExceeded,
    same_song,
    sync_mirror,
)
from features.spotify.mirror_targets import (
    DEEZER,
    SERVICE_NAMES,
    SERVICES,
    YOUTUBE,
    DeezerTarget,
    SpotifyTarget,
    YoutubeTarget,
    playlist_link,
)
from features.spotify.songs import SPOTIFY as ON_SPOTIFY
from features.spotify.songs import credit, in_order, native_target
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.errors import NotConnected
from src.core.logging import log_failure
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.mentions import NO_PINGS
from src.integrations import deezer
from src.integrations.spotify import SPOTIFY_UNAVAILABLE, SpotifyNotConnected
from src.integrations.youtube_playlists import YoutubeAccount

from ._base import SpotifyBase
from ._common import (
    SERVERS,
    SPOTIFY,
    SPOTIFY_ERRORS,
    ServerData,
    playlist_url,
    song_from,
    spotifymongoformat,
)
from .account import send_copy_login_ended

logger = logutil.init_logger(__name__)

FALLBACK_TITLE = "Playlist du serveur"
# Songs taken from a copy per run; the next run takes the rest.
IMPORTS_PER_RUN = 20
# More than this at once are announced in one message.
MAX_ANNOUNCED = 5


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
            if not native_target(ON_SPOTIFY, track.spotify_id) or not server.connected:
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
            report = await sync_mirror(
                server.repo,
                youtube,
                tracks,
                now=clock.now(),
                title=title,
                description=description,
            )
            await self._import_new(server, youtube, report.new)
            return report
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
            report = await sync_mirror(
                server.repo,
                copy,
                tracks,
                now=clock.now(),
                title=title,
                description=description,
                fill_isrc=fill_isrc,
            )
            await self._import_new(server, copy, report.new)
            return report

    async def _import_new(
        self, server: ServerData, target: YoutubeTarget | DeezerTarget, items: list[PresentItem]
    ) -> None:
        """What someone added on the copy joins the playlist, under Spotify's id when it has it.

        A song the playlist already has only gets its match there, when it had none.
        """
        items = items[:IMPORTS_PER_RUN]
        if not items:
            return
        service = target.service
        found = await target.describe([item.target_id for item in items])
        gone = [item.target_id for item in items if item.target_id not in found]
        if gone:
            await server.repo.ignore_mirror_items(service, gone)
        playlist = await server.repo.find_playlist_items({})
        added = []
        for item in items:
            entry = found.get(item.target_id)
            if entry is None:
                continue
            known = next(
                (
                    song
                    for song in playlist.values()
                    if same_song(
                        MirrorTrack.from_playlist_item(song), entry.track, video=entry.video
                    )
                ),
                None,
            )
            song = song_from(entry, service, service)
            if known is None and server.connected:
                # A video's length isn't the song's: it says nothing to Spotify.
                wanted = replace(entry.track, duration_s=None) if entry.video else entry.track
                try:
                    spotify_id = await SpotifyTarget(server.spotify).find(wanted)
                    if spotify_id and spotify_id in playlist:
                        known = playlist[spotify_id]
                    elif spotify_id:
                        track = await server.spotify.track(spotify_id)
                        song = spotifymongoformat(track, service)
                except SpotifyNotConnected:
                    pass
                except SPOTIFY_ERRORS as e:
                    # Its id would depend on the outage: the next run takes it.
                    logger.info("Ajouts sur %s remis à plus tard : %s", SERVICE_NAMES[service], e)
                    break
            if known is not None:
                await self._adopt(server, service, known, item.target_id)
                continue
            if item.added_at is not None:
                song["added_at"] = item.added_at
            if not native_target(service, song["_id"]):
                await server.repo.save_mirror_match(
                    service, MirrorTrack.from_playlist_item(song), item.target_id, None
                )
            if await server.repo.add_playlist_item(song):
                playlist[song["_id"]] = song
                added.append(song)
        if added:
            await self._announce_imports(server, service, added)

    async def _announce_imports(
        self, server: ServerData, service: str, songs: list[dict[str, Any]]
    ) -> None:
        """Never fails the run: the songs are in the playlist already."""
        try:
            channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
            if channel is None:
                return
            if len(songs) <= MAX_ANNOUNCED:
                for song in songs:
                    await self._announce_added(server, channel, song)
                return
            names = ", ".join(f"**{song['name']}**" for song in songs[:MAX_ANNOUNCED])
            await channel.send(
                f"🎵 {len(songs)} chansons ajoutées à la playlist par {credit(service)} : {names}…",
                allowed_mentions=NO_PINGS,
            )
        except Exception as e:
            log_failure(logger, "Ajouts depuis %s non annoncés : %s", service, e)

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
