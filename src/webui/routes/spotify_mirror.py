"""The copies of a server's playlist on Spotify, YouTube and Deezer (``features/spotify/mirror.py``).

``GET /api/servers/{id}/spotify/mirror`` feeds the "Copies de la playlist" card
of the Spotify module page: for each service, whether it is on and connected,
the playlist the bot made there, the tracks it couldn't find, a quota pause,
the last error. Read from the token file and MongoDB only: no API call.

The YouTube account is connected like the Spotify one (``routes/spotify.py``):

1. "Connecter YouTube" opens ``GET /spotify/youtube/auth/start?guild={id}``,
   which redirects to Google's consent page with the server's own app. The
   state, kept in a cookie, starts with the guild id.
2. Google comes back to ``GET /spotify/youtube/auth/callback``. The state names
   the server; the cookie proves this browser started the flow; the admin check
   runs again. The code is exchanged and the token written to
   ``data/youtube_mirror/<guild>.json``.

An admin also chooses a track's match by hand there: ``…/mirror/{service}/tracks``
lists the playlist with each track's match, ``…/candidates`` searches the service
for one track (as the bot would, or with the admin's words), and ``POST
…/match`` keeps the choice (``SpotifyRepository.set_manual_mirror_match``): never
searched again, and applied at the next run.

The server's Google app must list ``{webui.baseUrl}/spotify/youtube/auth/callback``
as an authorized redirect URI; the card shows it. Deezer has no flow: its
``arl`` cookie is a module secret, checked at the next run.
"""

import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from features.spotify import SpotifyRepository
from features.spotify.listen import ENABLED_BY, spotify_playlist_link
from features.spotify.mirror import MirrorTrack
from features.spotify.mirror_targets import (
    DEEZER,
    SERVICE_NAMES,
    SERVICES,
    SPOTIFY,
    YOUTUBE,
    deezer_candidates,
    playlist_link,
    ranked,
    search_query,
    spotify_candidates,
    track_link,
    youtube_candidates,
)
from features.spotify.songs import in_order, native_target, targets_on
from src.core import logging as logutil
from src.core.errors import IntegrationError, NotConnected
from src.core.logging import log_failure
from src.integrations import deezer
from src.integrations.spotify import (
    SPOTIFY_ERRORS,
    app_credentials,
    spotify_for,
)
from src.integrations.spotify import is_connected as spotify_connected
from src.integrations.youtube_playlists import (
    CALLBACK_PATH,
    account_summary,
    app_configured,
    authorize_url,
    exchange_code,
    save_token,
    stored_token,
)
from src.webui import audit
from src.webui.context import WebUIContext
from src.webui.guild_access import is_guild_id
from src.webui.oauth_flow import (
    callback_url,
    error_word,
    redirect_with_state,
    result_page,
    state_matches,
)

logger = logutil.init_logger("webui.routes.spotify_mirror")

STATE_COOKIE = "youtube_oauth_state"
MODULE = "moduleSpotify"
# Tracks not found, listed on the card.
MAX_UNMATCHED_SHOWN = 30
MAX_CANDIDATES = 15
# A service's id for a track: a Spotify or Deezer track, a YouTube video.
TARGET_ID = {
    "spotify": re.compile(r"[A-Za-z0-9]{22}"),
    "youtube": re.compile(r"[A-Za-z0-9_-]{11}"),
    "deezer": re.compile(r"\d{1,20}"),
}
COPIES = (SPOTIFY, *SERVICES)
# What a search on a service raises: its own error, an HTTP one.
SEARCH_ERRORS: tuple[type[Exception], ...] = (IntegrationError, *SPOTIFY_ERRORS)


class MatchRequest(BaseModel):
    spotify_id: str = Field(min_length=1, max_length=64)
    # None: the track isn't on that service, don't look for it again.
    target_id: str | None = Field(default=None, max_length=32)


def _callback_url() -> str:
    return callback_url(CALLBACK_PATH)


def _result_page(guild_id: str | None, *, ok: bool, message: str) -> HTMLResponse:
    page = f"module/{guild_id}/{MODULE}?" if guild_id else "?"
    return result_page(service="YouTube", ok=ok, message=message, back=page + "youtube_auth")


def _state_guild(state: str) -> str | None:
    guild, _, token = state.partition(".")
    return guild if token and is_guild_id(guild) else None


def _service(service: str) -> str:
    if service not in COPIES:
        raise HTTPException(status_code=404, detail="Service inconnu.")
    return service


async def _playlist_track(repo: SpotifyRepository, spotify_id: str) -> MirrorTrack:
    doc = await repo.get_playlist_item(spotify_id)
    if doc is None:
        raise HTTPException(
            status_code=404,
            detail="Ce titre n'est plus dans la playlist : recharge la page.",
        )
    return MirrorTrack.from_playlist_item(doc)


async def mirror_tracks(server_id: str, service: str) -> list[dict[str, Any]]:
    """The playlist, oldest first, with each track's match on *service*."""
    repo = SpotifyRepository(server_id)
    playlist = await repo.find_playlist_items({})
    matches = await repo.mirror_matches(service)
    rows = []
    for doc in in_order(playlist.values()):
        song_id = str(doc["_id"])
        match = matches.get(song_id)
        target = targets_on(service, [song_id], matches)[song_id]
        rows.append(
            {
                "spotify_id": str(doc["_id"]),
                "name": doc.get("name") or "",
                "artists": doc.get("artists") or [],
                "status": "found" if target else "unmatched" if match else "pending",
                "target_url": track_link(service, str(target)) if target else None,
                "manual": bool((match or {}).get("manual")),
                # Found on this very service: there is nothing to choose.
                "native": native_target(service, song_id) is not None,
            }
        )
    return rows


async def search_candidates(
    server_id: str, settings: dict[str, Any], service: str, track: MirrorTrack, typed: str
) -> list[dict[str, Any]]:
    """The service's results for *track*, best first, as the admin sees them.

    Searched with the admin's words (*typed*), else as the bot does: its query,
    and on Spotify and Deezer the track's ISRC first.
    """
    query = typed or search_query(track)
    if service == SPOTIFY:
        found = await spotify_candidates(
            spotify_for(server_id), query, None if typed else track.isrc
        )
    elif service == YOUTUBE:
        found = await youtube_candidates(query)
    else:
        api = deezer.api_url(settings)
        found = await deezer_candidates(api, query, None if typed else track.isrc)
    return [
        {
            "target_id": candidate.target_id,
            "title": candidate.title,
            "artists": list(candidate.artists),
            "duration_s": candidate.duration_s,
            "official": candidate.official,
            "video": candidate.video,
            "url": track_link(service, candidate.target_id),
            "recommended": points is not None,
        }
        for candidate, points in ranked(track, found)[:MAX_CANDIDATES]
    ]


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


async def mirror_status(server_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    """What the card shows for each service. Raises ``DatabaseError`` when MongoDB fails."""
    repo = SpotifyRepository(server_id)
    playlist = await repo.find_playlist_items({})
    services = []
    for service in COPIES:
        state = await repo.mirror_state(service) or {}
        matches = await repo.mirror_matches(service)
        targets = targets_on(service, playlist, matches)
        unmatched = [
            {
                "spotify_id": spotify_id,
                "name": playlist[spotify_id].get("name") or "",
                "artists": playlist[spotify_id].get("artists") or [],
            }
            for spotify_id, doc in matches.items()
            if spotify_id in playlist and not targets[spotify_id]
        ]
        found = sum(1 for target in targets.values() if target)
        playlist_id = state.get("playlist_id")
        if service == SPOTIFY:
            playlist_id = settings.get("spotifyPlaylistId")
            enabled = bool(playlist_id)
            configured = all(app_credentials(server_id))
            connected = spotify_connected(server_id)
            url = spotify_playlist_link(playlist_id)
        else:
            enabled = settings.get(ENABLED_BY[service]) is True
            url = playlist_link(service, str(playlist_id)) if playlist_id else ""
        if service == YOUTUBE:
            configured = app_configured(settings)
            connected = configured and stored_token(server_id) is not None
        elif service == DEEZER:
            configured = connected = deezer.configured(settings)
        error = state.get("last_error") or {}
        services.append(
            {
                "service": service,
                "name": SERVICE_NAMES[service],
                "enabled": enabled,
                "configured": configured,
                "connected": connected,
                "account": state.get("account_name"),
                "playlist_url": url or None,
                "tracks": len(playlist),
                "found": found,
                "pending": max(len(playlist) - found - len(unmatched), 0),
                "unmatched": unmatched[:MAX_UNMATCHED_SHOWN],
                "unmatched_count": len(unmatched),
                "synced_at": _iso(state.get("checked_at")),
                "paused_until": _iso(state.get("paused_until")),
                "last_error": (
                    {"message": str(error.get("message") or ""), "at": _iso(error.get("at"))}
                    if error
                    else None
                ),
            }
        )
    return {"services": services}


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/servers/{server_id}/spotify/mirror")
    async def api_spotify_mirror(request: Request, server_id: str):
        """Each copy of the playlist, from the token file and MongoDB."""
        await ctx.require_guild_admin(request, server_id)
        status = await mirror_status(server_id, ctx.module_settings(server_id, MODULE))
        try:
            status["callback_url"] = _callback_url()
        except HTTPException:
            status["callback_url"] = None  # webui.baseUrl unset: the card says so
        return JSONResponse(status)

    @router.get("/api/servers/{server_id}/spotify/mirror/{service}/tracks")
    async def api_spotify_mirror_tracks(request: Request, server_id: str, service: str):
        """Every track of the playlist with its match on *service*."""
        await ctx.require_guild_admin(request, server_id)
        return JSONResponse({"tracks": await mirror_tracks(server_id, _service(service))})

    @router.get("/api/servers/{server_id}/spotify/mirror/{service}/candidates")
    async def api_spotify_mirror_candidates(
        request: Request, server_id: str, service: str, spotify_id: str, q: str = ""
    ):
        """Search *service* for one track of the playlist (the bot's query, or *q*)."""
        await ctx.require_guild_admin(request, server_id)
        _service(service)
        track = await _playlist_track(SpotifyRepository(server_id), spotify_id)
        query = q.strip()[:200]
        try:
            candidates = await search_candidates(
                server_id, ctx.module_settings(server_id, MODULE), service, track, query
            )
        except NotConnected as e:
            raise HTTPException(
                status_code=409,
                detail=f"{SERVICE_NAMES[service]} n'est pas connecté : connecte-le, puis réessaie.",
            ) from e
        except SEARCH_ERRORS as e:
            log_failure(logger, "Mirror search on %s failed for %s: %s", service, server_id, e)
            raise HTTPException(
                status_code=502,
                detail=f"La recherche sur {SERVICE_NAMES[service]} n'a pas abouti : réessaie.",
            ) from e
        return JSONResponse({"query": query or search_query(track), "candidates": candidates})

    @router.post("/api/servers/{server_id}/spotify/mirror/{service}/match")
    async def api_spotify_mirror_match(
        request: Request, server_id: str, service: str, body: MatchRequest
    ):
        """Keep an admin's match for a track: copied at the next run, never searched again."""
        session = await ctx.require_guild_admin(request, server_id)
        _service(service)
        target_id = (body.target_id or "").strip() or None
        if target_id is not None and not TARGET_ID[service].fullmatch(target_id):
            raise HTTPException(status_code=422, detail="Identifiant de titre invalide.")
        if native_target(service, body.spotify_id):
            raise HTTPException(
                status_code=422,
                detail=f"Ce titre vient de {SERVICE_NAMES[service]} : il n'y a rien à choisir.",
            )
        repo = SpotifyRepository(server_id)
        track = await _playlist_track(repo, body.spotify_id)
        await repo.set_manual_mirror_match(service, track, target_id)
        await repo.mark_mirror_stale(service)
        await audit.record(
            server_id,
            session,
            "spotify.mirror_match",
            target=f"{track.name} ({SERVICE_NAMES[service]})",
            details={"spotify_id": track.spotify_id, "target_id": target_id},
        )
        return JSONResponse({"target_url": track_link(service, target_id) if target_id else None})

    @router.get("/spotify/youtube/auth/start")
    async def youtube_auth_start(request: Request, guild: str = ""):
        """Begin connecting *guild*'s YouTube account: redirect to Google's consent page."""
        await ctx.require_guild_admin(request, guild)
        redirect_uri = _callback_url()  # 400 while webui.baseUrl isn't set
        settings = ctx.module_settings(guild, MODULE)
        if not app_configured(settings):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Renseigne d'abord le Client ID et le code secret Google dans les réglages "
                    "du module, puis enregistre."
                ),
            )
        return redirect_with_state(
            ctx,
            request,
            lambda state: authorize_url(settings, redirect_uri, state),
            STATE_COOKIE,
            prefix=f"{guild}.",
        )

    @router.get("/spotify/youtube/auth/callback")
    async def youtube_auth_callback(
        request: Request,
        code: str = "",
        state: str = "",
        error: str = "",
    ):
        """Receive Google's redirect and exchange the code for the server's token."""
        guild = _state_guild(state)
        if error:
            return _result_page(
                guild, ok=False, message=f"Google a refusé l'autorisation ({error_word(error)})."
            )
        if guild is None or not state_matches(request, STATE_COOKIE, state):
            return _result_page(
                guild,
                ok=False,
                message="État OAuth invalide ou expiré. Relance le flux depuis le dashboard.",
            )
        # Still an admin there: the flow may have started before a demotion.
        session = await ctx.require_guild_admin(request, guild)
        if not code:
            return _result_page(guild, ok=False, message="Code d'autorisation manquant.")

        try:
            token = await exchange_code(ctx.module_settings(guild, MODULE), code, _callback_url())
            save_token(guild, token)
        except Exception as e:
            log_failure(logger, "YouTube token exchange failed for %s: %s", guild, e)
            return _result_page(
                guild,
                ok=False,
                message="Échec de l'échange du code. Voir les logs du bot pour le détail.",
            )

        channel = await account_summary(guild)
        logger.info(
            "YouTube connected for %s (channel=%s, by %s/%s)",
            guild,
            channel.get("id") if channel else "?",
            session.username,
            session.user_id,
        )
        await audit.record(
            guild,
            session,
            "youtube.authorize",
            details={"channel": channel.get("id")} if channel else None,
        )
        response = _result_page(
            guild,
            ok=True,
            message=(
                f"Connecté à la chaîne {channel['title']}." if channel else "Jeton enregistré."
            ),
        )
        response.delete_cookie(STATE_COOKIE)
        return response

    return router
