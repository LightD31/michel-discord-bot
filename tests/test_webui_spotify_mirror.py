"""The dashboard's side of the playlist copies (src/webui/routes/spotify_mirror.py).

The YouTube account is connected like the Spotify one: only the server's admins,
a state cookie naming the server, no free text sent back to the dashboard.
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import src.webui.routes.spotify_mirror as mirror_routes
from features.spotify.mirror import Candidate
from src.core.default_urls import DEEZER_API
from src.integrations import youtube_playlists
from src.integrations.spotify import SpotifyNotConnected
from src.webui.ratelimit import TrustedProxies

BASE = "https://michel.example"
APP = {
    "youtubeClientId": "cid",
    "youtubeClientSecret": "s3cret",  # pragma: allowlist secret
    "googleAuthUrl": "https://google.example/auth",
    "googleTokenUrl": "https://google.example/token",
    "youtubeApiUrl": "https://google.example/yt",
}


class Ctx:
    trusted_proxies = TrustedProxies(["127.0.0.1"])

    def __init__(self, manages=("123",), settings=None):
        self.manages = set(manages)
        self.settings = APP if settings is None else settings

    async def require_guild_admin(self, request, guild_id):
        if str(guild_id) not in self.manages:
            raise HTTPException(status_code=403, detail="no")
        return SimpleNamespace(username="camille", user_id="5")

    def module_settings(self, server_id, module_name):
        assert module_name == "moduleSpotify"
        return self.settings


def endpoint(path, ctx=None):
    router = mirror_routes.create_router(ctx or Ctx())
    return next(r.endpoint for r in router.routes if r.path == path)


def request(*, cookie=None):
    headers = [(b"host", b"michel.example")]
    if cookie:
        headers.append((b"cookie", f"{mirror_routes.STATE_COOKIE}={cookie}".encode()))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 5000),
            "server": ("michel.example", 80),
        }
    )


@pytest.fixture
def site(store_config):
    store_config({"config": {"webui": {"baseUrl": BASE}}, "servers": {}})


@pytest.fixture
def token_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube_playlists, "TOKEN_DIR", tmp_path / "youtube_mirror")
    return tmp_path / "youtube_mirror"


async def test_the_flow_starts_at_googles_consent_page_for_this_server(site):
    response = await endpoint("/spotify/youtube/auth/start")(request(), guild="123")
    location = urlsplit(response.headers["location"])
    query = parse_qs(location.query)
    assert location.netloc == "google.example" and query["client_id"] == ["cid"]
    assert query["state"][0].startswith("123.")
    assert query["redirect_uri"] == [f"{BASE}/spotify/youtube/auth/callback"]
    assert mirror_routes.STATE_COOKIE in response.headers["set-cookie"]


async def test_only_the_servers_admins_start_it_and_with_an_app(site):
    with pytest.raises(HTTPException) as refused:
        await endpoint("/spotify/youtube/auth/start")(request(), guild="999")
    assert refused.value.status_code == 403
    with pytest.raises(HTTPException) as missing:
        await endpoint("/spotify/youtube/auth/start", Ctx(settings={}))(request(), guild="123")
    assert missing.value.status_code == 400 and "Client ID" in missing.value.detail


async def test_the_callback_checks_the_state_and_sends_no_text_back(site):
    callback = endpoint("/spotify/youtube/auth/callback")
    page = await callback(request(), code="", state="123.t", error="<b>Pirate</b>")
    body = page.body.decode()
    assert "Pirate" not in body and "(inconnue)" in body
    assert 'href="/#/module/123/moduleSpotify?youtube_auth=error"' in body

    for state in ("tok", "../x.tok", "123."):
        page = await callback(request(cookie=state), code="c", state=state, error="")
        assert page.status_code == 400
    page = await callback(request(cookie="123.other"), code="c", state="123.t", error="")
    assert page.status_code == 400 and "expiré" in page.body.decode()

    with pytest.raises(HTTPException):
        await endpoint("/spotify/youtube/auth/callback", Ctx(manages=()))(
            request(cookie="123.t"), code="c", state="123.t", error=""
        )
    page = await callback(request(cookie="123.t"), code="", state="123.t", error="")
    assert "manquant" in page.body.decode()


async def test_a_connected_account_is_saved_and_audited(site, token_dir, monkeypatch):
    audited = []

    async def exchange_code(settings, code, redirect_uri):
        assert (code, redirect_uri) == ("c0de", f"{BASE}/spotify/youtube/auth/callback")
        return {"access_token": "a", "refresh_token": "r", "expires_at": 1}

    async def account_summary(guild):
        return {"id": "UC1", "title": "Ma chaîne"}

    async def record(guild, session, action, **kwargs):
        audited.append((guild, action, kwargs))

    monkeypatch.setattr(mirror_routes, "exchange_code", exchange_code)
    monkeypatch.setattr(mirror_routes, "account_summary", account_summary)
    monkeypatch.setattr(mirror_routes.audit, "record", record)

    callback = endpoint("/spotify/youtube/auth/callback")
    page = await callback(request(cookie="123.t"), code="c0de", state="123.t", error="")
    assert page.status_code == 200 and "Ma chaîne" in page.body.decode()
    assert youtube_playlists.stored_token("123")["refresh_token"] == "r"
    assert audited == [("123", "youtube.authorize", {"details": {"channel": "UC1"}})]


async def test_a_failed_exchange_says_where_to_look(site, token_dir, monkeypatch):
    async def exchange_code(settings, code, redirect_uri):
        raise youtube_playlists.YoutubeError("refusé", status=400)

    monkeypatch.setattr(mirror_routes, "exchange_code", exchange_code)
    page = await endpoint("/spotify/youtube/auth/callback")(
        request(cookie="123.t"), code="c", state="123.t", error=""
    )
    assert page.status_code == 400 and "logs" in page.body.decode()
    assert youtube_playlists.stored_token("123") is None


class Repo:
    AT = datetime(2026, 12, 17, 20, 0, tzinfo=UTC)

    def __init__(self, guild_id):
        pass

    async def find_playlist_items(self, query):
        return {"a": {}, "b": {"name": "B", "artists": ["X"]}, "c": {}}

    async def mirror_state(self, service):
        if service == "youtube":
            return {
                "playlist_id": "PL1",
                "account_name": "Ma chaîne",
                "checked_at": self.AT,
                "paused_until": self.AT,
            }
        return {"last_error": {"message": "Deezer n'est pas connecté", "at": self.AT}}

    async def mirror_matches(self, service):
        if service == "youtube":
            return {
                "a": {"target_id": "v1"},
                "b": {"target_id": None},
                "gone": {"target_id": None, "name": "Old"},
            }
        return {}


async def test_the_card_shows_each_copy(site, token_dir, monkeypatch):
    monkeypatch.setattr(mirror_routes, "SpotifyRepository", Repo)
    youtube_playlists.save_token("123", {"refresh_token": "r"})
    settings = {**APP, "mirrorYoutube": True}  # no Deezer cookie
    response = await endpoint("/api/servers/{server_id}/spotify/mirror", Ctx(settings=settings))(
        request(), server_id="123"
    )
    status = json.loads(response.body)
    spotify, youtube, deezer = status["services"]
    assert not spotify["enabled"] and spotify["playlist_url"] is None
    assert status["callback_url"] == f"{BASE}/spotify/youtube/auth/callback"
    assert youtube["enabled"] and youtube["configured"] and youtube["connected"]
    assert youtube["playlist_url"] == "https://music.youtube.com/playlist?list=PL1"
    assert (youtube["tracks"], youtube["found"], youtube["pending"]) == (3, 1, 1)
    assert youtube["unmatched"] == [{"spotify_id": "b", "name": "B", "artists": ["X"]}]
    assert youtube["synced_at"] == Repo.AT.isoformat()
    assert not deezer["enabled"] and not deezer["configured"]
    assert deezer["last_error"]["message"] == "Deezer n'est pas connecté"
    assert deezer["playlist_url"] is None


async def test_the_card_says_when_the_dashboard_url_is_missing(store_config, monkeypatch):
    store_config({"config": {}, "servers": {}})
    monkeypatch.setattr(mirror_routes, "SpotifyRepository", Repo)
    response = await endpoint("/api/servers/{server_id}/spotify/mirror")(request(), server_id="123")
    assert json.loads(response.body)["callback_url"] is None


# --- Choosing a match by hand ------------------------------------------------------


class PlaylistRepo(Repo):
    """The playlist and what the admin's choices wrote."""

    chosen: list = []
    stale: list = []

    async def find_playlist_items(self, query):
        return {
            "b": {"_id": "b", "name": "B", "artists": ["X"], "added_at": "2026-02-01"},
            "a": {"_id": "a", "name": "A", "added_at": datetime(2026, 1, 1, tzinfo=UTC)},
            "c": {"_id": "c", "name": "C", "added_at": "2026-03-01"},
        }

    async def mirror_matches(self, service):
        return {
            "a": {"target_id": "dQw4w9WgXcQ", "manual": True},
            "b": {"target_id": None},
        }

    async def get_playlist_item(self, spotify_id):
        return (await self.find_playlist_items({})).get(spotify_id)

    async def set_manual_mirror_match(self, service, track, target_id):
        PlaylistRepo.chosen.append((service, track.spotify_id, target_id))

    async def mark_mirror_stale(self, service):
        PlaylistRepo.stale.append(service)


@pytest.fixture
def playlist(monkeypatch):
    PlaylistRepo.chosen, PlaylistRepo.stale = [], []
    monkeypatch.setattr(mirror_routes, "SpotifyRepository", PlaylistRepo)


async def test_the_list_shows_every_track_and_its_match(site, playlist):
    response = await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/tracks")(
        request(), server_id="123", service="youtube"
    )
    tracks = json.loads(response.body)["tracks"]
    assert [(t["spotify_id"], t["status"], t["manual"]) for t in tracks] == [
        ("a", "found", True),
        ("b", "unmatched", False),
        ("c", "pending", False),
    ]
    assert tracks[0]["target_url"] == "https://music.youtube.com/watch?v=dQw4w9WgXcQ"
    with pytest.raises(HTTPException) as unknown:
        await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/tracks")(
            request(), server_id="123", service="tidal"
        )
    assert unknown.value.status_code == 404


async def test_the_candidates_are_youtubes_results_best_first(site, playlist, monkeypatch):
    queries = []

    async def youtube_candidates(query):
        queries.append(query)
        return [
            Candidate("x", "Other song", ("Z",)),
            Candidate("y", "B", ("X",), 200, official=True),
        ]

    monkeypatch.setattr(mirror_routes, "youtube_candidates", youtube_candidates)
    candidates = endpoint("/api/servers/{server_id}/spotify/mirror/{service}/candidates")
    response = await candidates(request(), server_id="123", service="youtube", spotify_id="b")
    data = json.loads(response.body)
    assert data["query"] == "X B" and queries == ["X B"]
    assert [(c["target_id"], c["recommended"]) for c in data["candidates"]] == [
        ("y", True),
        ("x", False),
    ]
    assert data["candidates"][0]["url"] == "https://music.youtube.com/watch?v=y"

    await candidates(request(), server_id="123", service="youtube", spotify_id="b", q=" my words ")
    assert queries[-1] == "my words"

    with pytest.raises(HTTPException) as gone:
        await candidates(request(), server_id="123", service="youtube", spotify_id="zzz")
    assert gone.value.status_code == 404


async def test_a_failed_search_is_a_502_without_the_services_text(site, playlist, monkeypatch):
    async def youtube_candidates(query):
        raise youtube_playlists.YoutubeError("secret detail", status=0)

    monkeypatch.setattr(mirror_routes, "youtube_candidates", youtube_candidates)
    with pytest.raises(HTTPException) as failed:
        await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/candidates")(
            request(), server_id="123", service="youtube", spotify_id="b"
        )
    assert failed.value.status_code == 502 and "secret" not in failed.value.detail


async def test_deezers_candidates_come_from_the_configured_api(site, playlist, monkeypatch):
    seen = []

    async def deezer_candidates(api, query, isrc=None):
        seen.append((api, query, isrc))
        return []

    monkeypatch.setattr(mirror_routes, "deezer_candidates", deezer_candidates)
    candidates = endpoint(
        "/api/servers/{server_id}/spotify/mirror/{service}/candidates",
        Ctx(settings={"deezerApiUrl": "https://api"}),
    )
    await candidates(request(), server_id="123", service="deezer", spotify_id="b")
    assert seen == [("https://api", "X B", None)]
    await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/candidates")(
        request(), server_id="123", service="deezer", spotify_id="b"
    )
    assert seen[1] == (DEEZER_API, "X B", None)


async def test_an_admins_choice_is_kept_and_audited(site, playlist, monkeypatch):
    audited = []

    async def record(guild, session, action, **kwargs):
        audited.append((action, kwargs))

    monkeypatch.setattr(mirror_routes.audit, "record", record)
    match = endpoint("/api/servers/{server_id}/spotify/mirror/{service}/match")
    body = mirror_routes.MatchRequest(spotify_id="b", target_id=" dQw4w9WgXcQ ")
    response = await match(request(), server_id="123", service="youtube", body=body)
    assert json.loads(response.body)["target_url"].endswith("v=dQw4w9WgXcQ")
    assert PlaylistRepo.chosen == [("youtube", "b", "dQw4w9WgXcQ")]
    assert PlaylistRepo.stale == ["youtube"]
    assert audited[0][0] == "spotify.mirror_match"
    assert audited[0][1]["details"] == {"spotify_id": "b", "target_id": "dQw4w9WgXcQ"}

    none = mirror_routes.MatchRequest(spotify_id="b", target_id=None)
    response = await match(request(), server_id="123", service="deezer", body=none)
    assert json.loads(response.body)["target_url"] is None
    assert PlaylistRepo.chosen[-1] == ("deezer", "b", None)


@pytest.mark.parametrize(
    ("service", "target"),
    [("youtube", "short"), ("youtube", "https://youtu.be/x"), ("deezer", "12a"), ("deezer", "$gt")],
)
async def test_a_malformed_choice_is_refused(site, playlist, service, target):
    with pytest.raises(HTTPException) as refused:
        await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/match")(
            request(),
            server_id="123",
            service=service,
            body=mirror_routes.MatchRequest(spotify_id="b", target_id=target),
        )
    assert refused.value.status_code == 422
    assert PlaylistRepo.chosen == []


async def test_only_admins_choose(site, playlist):
    with pytest.raises(HTTPException) as refused:
        await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/match")(
            request(),
            server_id="999",
            service="youtube",
            body=mirror_routes.MatchRequest(spotify_id="b", target_id="dQw4w9WgXcQ"),
        )
    assert refused.value.status_code == 403


# --- Spotify, one of the copies -----------------------------------------------------


async def test_the_card_says_what_spotify_is_missing(site, token_dir, monkeypatch):
    class FromElsewhere(Repo):
        async def find_playlist_items(self, query):
            return {"sp": {}, "yt-x": {"name": "Remix"}, "dz-1": {}}

        async def mirror_matches(self, service):
            return {"yt-x": {"target_id": None}} if service == "spotify" else {}

    monkeypatch.setattr(mirror_routes, "SpotifyRepository", FromElsewhere)
    response = await endpoint(
        "/api/servers/{server_id}/spotify/mirror", Ctx(settings={"spotifyPlaylistId": "spl"})
    )(request(), server_id="123")
    spotify, youtube, _ = json.loads(response.body)["services"]
    assert spotify["enabled"] and spotify["playlist_url"].endswith("/playlist/spl")
    assert (spotify["found"], spotify["pending"], spotify["unmatched_count"]) == (1, 1, 1)
    assert spotify["unmatched"][0]["name"] == "Remix"
    assert youtube["found"] == 1  # the one found there


async def test_a_song_found_on_a_service_has_no_match_to_choose_there(site, playlist):
    tracks = endpoint("/api/servers/{server_id}/spotify/mirror/{service}/tracks")
    response = await tracks(request(), server_id="123", service="spotify")
    rows = json.loads(response.body)["tracks"]
    assert all(row["native"] and row["status"] == "found" for row in rows)
    match = endpoint("/api/servers/{server_id}/spotify/mirror/{service}/match")
    with pytest.raises(HTTPException) as refused:
        await match(
            request(),
            server_id="123",
            service="spotify",
            body=mirror_routes.MatchRequest(spotify_id="a", target_id="x" * 22),
        )
    assert refused.value.status_code == 422 and PlaylistRepo.chosen == []


async def test_a_search_on_spotify_needs_its_account(site, playlist, monkeypatch):
    async def spotify_candidates(client, query, isrc=None):
        raise SpotifyNotConnected()

    monkeypatch.setattr(mirror_routes, "spotify_candidates", spotify_candidates)
    with pytest.raises(HTTPException) as refused:
        await endpoint("/api/servers/{server_id}/spotify/mirror/{service}/candidates")(
            request(), server_id="123", service="spotify", spotify_id="b"
        )
    assert refused.value.status_code == 409 and "Spotify" in refused.value.detail
