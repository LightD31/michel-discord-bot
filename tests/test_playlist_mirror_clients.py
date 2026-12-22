"""The Deezer and YouTube clients of the playlist copies, against local HTTP servers.

``src/integrations/deezer.py`` (the gateway, logged in by an ``arl`` cookie, and
the public API) and ``src/integrations/youtube_playlists.py`` (Google's OAuth
tokens and the YouTube Data API).
"""

import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.core import default_urls
from src.core.http import http_client
from src.integrations import deezer, youtube_playlists
from src.integrations.youtube_playlists import (
    YoutubeAccount,
    YoutubeError,
    YoutubeNotConnected,
)

GOOD_ARL = "good-arl"  # pragma: allowlist secret


@pytest.fixture
async def serve():
    """Start an aiohttp app on localhost; yields ``start(app) -> base URL``."""
    servers: list[TestServer] = []

    async def start(app: web.Application) -> str:
        server = TestServer(app)
        await server.start_server()
        servers.append(server)
        return str(server.make_url("")).rstrip("/")

    yield start
    for server in servers:
        await server.close()
    await http_client.close()


# --- Deezer's gateway ---------------------------------------------------------------


def deezer_gateway(calls: list[tuple[str, dict]], *, expire_token_once=False):
    state = {"expired": expire_token_once}

    async def handler(request: web.Request) -> web.Response:
        method = request.query["method"]
        body = await request.json()
        calls.append((method, body))
        if method == "deezer.getUserData":
            assert request.query["api_token"] == ""
            if request.cookies.get("arl") != GOOD_ARL:
                return web.json_response({"error": [], "results": {"USER": {"USER_ID": 0}}})
            response = web.json_response(
                {
                    "error": [],
                    "results": {
                        "checkForm": "tok3n",
                        "USER": {"USER_ID": 42, "BLOG_NAME": "Michel"},
                    },
                }
            )
            response.set_cookie("sid", "s1d")
            return response
        # Every other call carries the session Deezer opened and its token.
        assert request.cookies.get("sid") == "s1d"
        assert request.query["api_token"] == "tok3n"
        if state["expired"]:
            state["expired"] = False
            return web.json_response({"error": {"VALID_TOKEN_REQUIRED": "x"}, "results": {}})
        if method == "playlist.getSongs":
            if body["PLAYLIST_ID"] == "gone":
                return web.json_response({"error": {"DATA_ERROR": "x"}, "results": {}})
            return web.json_response(
                {"error": [], "results": {"data": [{"SNG_ID": "1"}, {"SNG_ID": 2}, {}]}}
            )
        if method == "playlist.create":
            return web.json_response({"error": [], "results": 777})
        if method == "playlist.addSongs":
            return web.json_response({"error": {"GATEWAY_ERROR": "busy"}, "results": {}})
        return web.json_response({"error": [], "results": True})

    app = web.Application()
    app.router.add_post("/gw", handler)
    return app


async def test_the_arl_logs_the_session_in_and_its_cookies_stay_its_own(serve):
    calls: list[tuple[str, dict]] = []
    base = await serve(deezer_gateway(calls))
    async with deezer.DeezerSession(f"{base}/gw", GOOD_ARL) as session:
        assert (session.user_id, session.user_name) == ("42", "Michel")
        assert await session.playlist_song_ids("p") == ["1", "2"]
        assert await session.create_playlist("T" * 200, "d", public=False) == "777"
        await session.delete_songs("p", ["1"])
    created = dict(calls)["playlist.create"]
    assert len(created["title"]) == 100 and created["status"] == deezer.PRIVATE
    assert dict(calls)["playlist.deleteSongs"] == {"playlist_id": "p", "songs": [["1", 0]]}
    # Nothing of Deezer's reached the bot's shared session.
    shared = await http_client.session()
    assert not [c for c in shared.cookie_jar if c.key in {"arl", "sid"}]


async def test_an_expired_arl_is_not_connected(serve):
    base = await serve(deezer_gateway([]))
    with pytest.raises(deezer.DeezerNotConnected) as caught:
        async with deezer.DeezerSession(f"{base}/gw", "old-arl"):
            pass
    assert caught.value.ended


@pytest.mark.parametrize(
    "answer", [{"error": {"GATEWAY_ERROR": "busy"}, "results": {}}, {"error": [], "results": {}}]
)
async def test_an_outage_of_deezer_says_nothing_of_the_arl(serve, answer):
    async def handler(request: web.Request) -> web.Response:
        return web.json_response(answer)

    app = web.Application()
    app.router.add_post("/gw", handler)
    base = await serve(app)
    with pytest.raises(deezer.DeezerError):
        async with deezer.DeezerSession(f"{base}/gw", GOOD_ARL):
            pass


async def test_an_expired_session_token_is_renewed_once(serve):
    calls: list[tuple[str, dict]] = []
    base = await serve(deezer_gateway(calls, expire_token_once=True))
    async with deezer.DeezerSession(f"{base}/gw", GOOD_ARL) as session:
        assert await session.playlist_song_ids("p") == ["1", "2"]
    assert [m for m, _ in calls].count("deezer.getUserData") == 2


async def test_deezers_errors_say_what_failed(serve):
    base = await serve(deezer_gateway([]))
    async with deezer.DeezerSession(f"{base}/gw", GOOD_ARL) as session:
        with pytest.raises(deezer.DeezerPlaylistGone):
            await session.playlist_song_ids("gone")
        with pytest.raises(deezer.DeezerError, match="GATEWAY_ERROR"):
            await session.add_songs("p", ["1"])


async def test_an_unreachable_gateway_is_a_deezer_error():
    with pytest.raises(deezer.DeezerError, match="deezer.getUserData"):
        async with deezer.DeezerSession("http://127.0.0.1:9/gw", GOOD_ARL):
            pass


def test_the_settings_say_whether_deezer_is_configured(store_config):
    settings = {"deezerArl": f" {GOOD_ARL} "}
    store_config(
        {"config": {"deezer": {"deezerGatewayUrl": "https://gw", "deezerApiUrl": "https://api/"}}}
    )
    assert deezer.configured(settings) and deezer.api_url() == "https://api"
    assert deezer.gateway_url() == "https://gw"
    assert deezer.arl(settings) == GOOD_ARL
    assert not deezer.configured({**settings, "deezerArl": ""})


@pytest.mark.parametrize(
    "config", [{}, {"deezer": {"deezerGatewayUrl": "", "deezerApiUrl": None}, "youtube": None}]
)
def test_the_public_addresses_are_used_while_the_settings_are_empty(store_config, config):
    store_config({"config": config})
    assert deezer.gateway_url() == default_urls.DEEZER_GATEWAY
    assert deezer.api_url() == default_urls.DEEZER_API

    app = {"youtubeClientId": "id", "youtubeClientSecret": "s"}  # pragma: allowlist secret
    assert youtube_playlists.app_configured(app)
    assert not youtube_playlists.app_configured({"youtubeClientId": "id"})
    url = youtube_playlists.authorize_url(app, "https://bot/cb", "st")
    assert url.startswith(f"{default_urls.GOOGLE_AUTH}?client_id=id&")


def test_a_servers_settings_no_longer_name_the_addresses(store_config):
    """They are the bot's: what a server still has under those names is ignored."""
    own = {
        "youtubeClientId": "id",
        "youtubeClientSecret": "s",  # pragma: allowlist secret
        "googleAuthUrl": "https://elsewhere.example",
    }
    store_config({"config": {}, "servers": {"1": {"moduleSpotify": own}}})
    url = youtube_playlists.authorize_url(own, "https://bot/cb", "st")
    assert url.startswith(default_urls.GOOGLE_AUTH)


# --- Deezer's public API --------------------------------------------------------------


async def test_a_track_is_found_by_its_isrc(monkeypatch):
    fetched = []

    async def fetch(url, return_type="text", params=None, **kwargs):
        fetched.append(url)
        return {
            "https://api/track/isrc:FRUM70902424": {"id": 6297555, "readable": True},
            "https://api/track/isrc:GBDUW0000053": {"id": 1, "readable": False},
        }.get(url, {"error": {"code": 800}})

    monkeypatch.setattr(deezer, "fetch", fetch)
    assert (await deezer.track_by_isrc("https://api", " frum70902424 "))["id"] == 6297555
    assert await deezer.track_by_isrc("https://api", "GBDUW0000053") is None  # not playable
    assert await deezer.track_by_isrc("https://api", "USXXX9999999") is None
    assert await deezer.track_by_isrc("https://api", "../../user/me") is None
    assert "https://api/track/isrc:../../user/me" not in fetched


async def test_the_plain_search_follows_a_strict_one_that_finds_nothing(monkeypatch):
    queries = []

    async def fetch(url, return_type="text", params=None, **kwargs):
        queries.append(params["q"])
        if params["q"].startswith("artist:"):
            return {"data": [], "total": 0}
        return {"data": [{"id": 1, "readable": True}, {"id": 2, "readable": False}]}

    monkeypatch.setattr(deezer, "fetch", fetch)
    rows = await deezer.search_tracks("https://api", 'Sto"mae', "Formidable")
    assert [r["id"] for r in rows] == [1]
    assert queries == ['artist:"Sto mae" track:"Formidable"', 'Sto"mae Formidable']
    assert await deezer.search_tracks("https://api", "", "x") == rows
    assert queries[-1] == "x"


# --- Google's OAuth and the YouTube Data API ------------------------------------------------


@pytest.fixture
def token_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube_playlists, "TOKEN_DIR", tmp_path / "youtube_mirror")
    return tmp_path / "youtube_mirror"


def google(log: list, *, refresh_error: str = "", quota_on: str = ""):
    """Google's token endpoint and a few YouTube Data API calls."""

    async def token(request: web.Request) -> web.Response:
        form = dict(await request.post())
        log.append(("token", form))
        if form["client_secret"] != "s3cret":  # pragma: allowlist secret
            return web.json_response({"error": "invalid_client"}, status=401)
        if form["grant_type"] == "refresh_token":
            if refresh_error:
                return web.json_response({"error": refresh_error}, status=400)
            return web.json_response({"access_token": "fresh", "expires_in": 3599})
        if form["code"] == "no-refresh":
            return web.json_response({"access_token": "a", "expires_in": 3599})
        return web.json_response(
            {"access_token": "first", "refresh_token": "r3fresh", "expires_in": 3599}
        )

    def authorized(request: web.Request) -> bool:
        return request.headers.get("Authorization") == "Bearer fresh"

    async def api(request: web.Request) -> web.Response:
        endpoint = request.match_info["endpoint"]
        log.append((request.method, endpoint, dict(request.query)))
        if not authorized(request):
            return web.json_response({"error": {"code": 401}}, status=401)
        if endpoint == quota_on:
            return web.json_response(
                {"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}]}}, status=403
            )
        if endpoint == "channels":
            return web.json_response({"items": [{"id": "UC1", "snippet": {"title": "Ma chaîne"}}]})
        if endpoint == "playlists":
            body = await request.json()
            log.append(("body", body))
            return web.json_response({"id": "PL1"})
        if endpoint == "playlistItems" and request.method == "GET":
            if request.query.get("pageToken") != "p2":
                return web.json_response(
                    {
                        "items": [{"id": "it1", "contentDetails": {"videoId": "v1"}}],
                        "nextPageToken": "p2",
                    }
                )
            return web.json_response(
                {"items": [{"id": "it2", "contentDetails": {"videoId": "v2"}}]}
            )
        if endpoint == "playlistItems" and request.method == "DELETE":
            return web.Response(status=204)
        if endpoint == "playlistItems":
            body = await request.json()
            if body["snippet"]["resourceId"]["videoId"] == "gone":
                return web.json_response(
                    {"error": {"code": 404, "errors": [{"reason": "videoNotFound"}]}}, status=404
                )
            return web.json_response({"id": "new"})
        return web.Response(status=502, text="<html>bad gateway</html>")

    app = web.Application()
    app.router.add_post("/token", token)
    app.router.add_route("*", "/yt/{endpoint}", api)
    return app


@pytest.fixture
def app_settings(store_config):
    """A server's Google app, with Google (the bot's global addresses) answering at *base*."""

    def settings(base: str) -> dict:
        store_config(
            {
                "config": {
                    "youtube": {
                        "googleAuthUrl": f"{base}/auth",
                        "googleTokenUrl": f"{base}/token",
                        "youtubeApiUrl": f"{base}/yt/",
                    }
                }
            }
        )
        return {
            "youtubeClientId": "cid",
            "youtubeClientSecret": "s3cret",  # pragma: allowlist secret
        }

    return settings


def test_the_consent_page_asks_for_a_refresh_token(app_settings):
    url = youtube_playlists.authorize_url(app_settings("https://g"), "https://cb", "1.st")
    query = parse_qs(urlsplit(url).query)
    assert url.startswith("https://g/auth?")
    assert query["scope"] == [youtube_playlists.SCOPE]
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]
    assert query["client_id"] == ["cid"] and query["state"] == ["1.st"]
    assert "s3cret" not in url


async def test_the_code_is_exchanged_with_the_secret_in_the_body(serve, token_dir, app_settings):
    log: list = []
    base = await serve(google(log))
    token = await youtube_playlists.exchange_code(app_settings(base), "c0de", "https://cb")
    assert token["refresh_token"] == "r3fresh"
    assert token["expires_at"] >= int(time.time()) + 3500
    assert log[0][1]["code"] == "c0de" and log[0][1]["redirect_uri"] == "https://cb"

    with pytest.raises(YoutubeError, match="renouvellement"):
        await youtube_playlists.exchange_code(app_settings(base), "no-refresh", "https://cb")
    with pytest.raises(YoutubeNotConnected):
        settings = {
            **app_settings(base),
            "youtubeClientSecret": "wrong",  # pragma: allowlist secret
        }
        await youtube_playlists.exchange_code(settings, "c0de", "https://cb")


async def test_the_token_file_is_private_and_needs_a_refresh_token(token_dir):
    youtube_playlists.save_token("123", {"access_token": "a", "refresh_token": "r"})
    path = youtube_playlists.token_path("123")
    assert path.stat().st_mode & 0o777 == 0o600
    assert youtube_playlists.stored_token("123")["refresh_token"] == "r"
    path.write_text(json.dumps({"access_token": "a"}))
    assert youtube_playlists.stored_token("123") is None
    path.write_text("{oops")
    assert youtube_playlists.stored_token("123") is None
    assert youtube_playlists.stored_token("456") is None


def test_an_account_needs_the_app_and_a_token(store_config, token_dir, app_settings):
    store_config({"config": {}, "servers": {"123": {"moduleSpotify": app_settings("https://g")}}})
    assert not youtube_playlists.is_connected("123")
    youtube_playlists.save_token("123", {"refresh_token": "r"})
    assert youtube_playlists.is_connected("123")
    with pytest.raises(YoutubeNotConnected):
        YoutubeAccount("123", {})


async def test_an_expired_token_is_refreshed_and_kept(serve, token_dir, app_settings):
    log: list = []
    base = await serve(google(log))
    youtube_playlists.save_token(
        "123", {"access_token": "old", "refresh_token": "r3fresh", "expires_at": 0}
    )
    account = YoutubeAccount("123", app_settings(base))
    assert await account.channel() == ("UC1", "Ma chaîne")
    stored = youtube_playlists.stored_token("123")
    assert stored["access_token"] == "fresh" and stored["refresh_token"] == "r3fresh"
    # Fresh now: the next call doesn't ask Google again.
    await account.channel()
    assert [entry[0] for entry in log].count("token") == 1


async def test_an_account_connected_during_a_refresh_is_kept(token_dir, app_settings, monkeypatch):
    """The refresh wrote the old account back over the one an admin had just connected."""
    old = {"access_token": "old", "refresh_token": "old-r", "expires_at": 0}
    new = {"access_token": "new", "refresh_token": "new-r", "expires_at": 4102444800}
    youtube_playlists.save_token("123", old)

    async def slow_google(settings, form):
        youtube_playlists.save_token("123", new)
        return {"access_token": "old-again", "expires_in": 3599}

    monkeypatch.setattr(youtube_playlists, "_token_request", slow_google)
    account = YoutubeAccount("123", app_settings("https://g"))
    assert await account._access_token() == "new"
    assert youtube_playlists.stored_token("123") == new


async def test_a_refused_access_token_is_renewed_once(serve, token_dir, app_settings):
    log: list = []
    base = await serve(google(log))
    future = int(time.time()) + 3600
    youtube_playlists.save_token(
        "123", {"access_token": "revoked", "refresh_token": "r", "expires_at": future}
    )
    assert await YoutubeAccount("123", app_settings(base)).channel() == ("UC1", "Ma chaîne")
    assert [entry[0] for entry in log] == ["GET", "token", "GET"]


@pytest.mark.parametrize(("error", "ended"), [("invalid_grant", True), ("invalid_client", False)])
async def test_a_revoked_account_is_not_connected(serve, token_dir, error, ended, app_settings):
    """Only ``invalid_grant`` is about the account: the other is the app's wrong secret."""
    base = await serve(google([], refresh_error=error))
    youtube_playlists.save_token("123", {"refresh_token": "r", "expires_at": 0})
    with pytest.raises(YoutubeNotConnected) as caught:
        await YoutubeAccount("123", app_settings(base)).channel()
    assert caught.value.ended is ended
    token_dir.joinpath("123.json").unlink()
    with pytest.raises(YoutubeNotConnected) as caught:
        await YoutubeAccount("123", app_settings(base)).channel()
    assert not caught.value.ended


async def test_the_playlist_calls(serve, token_dir, app_settings):
    log: list = []
    base = await serve(google(log))
    youtube_playlists.save_token("123", {"refresh_token": "r", "expires_at": 0})
    account = YoutubeAccount("123", app_settings(base))

    assert await account.create_playlist("Titre", "Desc", "unlisted") == "PL1"
    body = next(entry[1] for entry in log if entry[0] == "body")
    assert body["status"] == {"privacyStatus": "unlisted"}
    assert await account.playlist_items("PL1") == [("it1", "v1"), ("it2", "v2")]
    await account.insert_item("PL1", "v3")
    await account.delete_item("it1")
    with pytest.raises(YoutubeError) as gone:
        await account.insert_item("PL1", "gone")
    assert gone.value.not_found and gone.value.reason == "videoNotFound"


async def test_a_spent_quota_and_an_html_error_are_youtube_errors(serve, token_dir, app_settings):
    base = await serve(google([], quota_on="channels"))
    youtube_playlists.save_token("123", {"refresh_token": "r", "expires_at": 0})
    account = YoutubeAccount("123", app_settings(base))
    with pytest.raises(YoutubeError) as spent:
        await account.channel()
    assert spent.value.quota and spent.value.status == 403
    with pytest.raises(YoutubeError) as html:
        await account._call("GET", "unknown", {})
    assert html.value.status == 502 and not html.value.quota


async def test_an_account_without_a_channel_says_so(serve, token_dir, monkeypatch, app_settings):
    base = await serve(google([]))
    youtube_playlists.save_token("123", {"refresh_token": "r", "expires_at": 0})
    account = YoutubeAccount("123", app_settings(base))

    async def no_channel(*args, **kwargs):
        return {"items": []}

    monkeypatch.setattr(account, "_call", no_channel)
    with pytest.raises(YoutubeError, match="pas de chaîne"):
        await account.channel()


async def test_the_account_summary_is_none_when_it_cant_be_read(store_config, token_dir):
    store_config({"config": {}, "servers": {}})
    assert await youtube_playlists.account_summary("123") is None


# --- YouTube Music's search ----------------------------------------------------------------


async def test_the_search_runs_off_the_loop_and_keeps_only_videos(monkeypatch):
    class Client:
        def search(self, query, filter, limit):
            assert (query, filter, limit) == ("q", "songs", 8)
            return [{"videoId": "v1"}, {"browseId": "artist"}, "junk"]

    monkeypatch.setattr(youtube_playlists, "_search_client", Client())
    assert await youtube_playlists.search_music("q", "songs") == [{"videoId": "v1"}]


async def test_a_failed_search_is_a_youtube_error(monkeypatch):
    class Client:
        def search(self, *args, **kwargs):
            raise Exception("Server returned HTTP 400")

    monkeypatch.setattr(youtube_playlists, "_search_client", Client())
    with pytest.raises(YoutubeError, match="recherche YouTube Music"):
        await youtube_playlists.search_music("q", "songs")


async def test_a_search_that_hangs_is_abandoned(monkeypatch):
    import threading

    release = threading.Event()

    class Client:
        def search(self, *args, **kwargs):
            release.wait(5)
            return []

    monkeypatch.setattr(youtube_playlists, "_search_client", Client())
    monkeypatch.setattr(youtube_playlists, "SEARCH_TIMEOUT", 0.05)
    try:
        with pytest.raises(YoutubeError, match="trop longue"):
            await youtube_playlists.search_music("q", "songs")
    finally:
        release.set()
