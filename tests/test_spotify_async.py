"""spotipy is synchronous: every call must run off the event loop, one at a time.

And each server goes through its own account (P36): its app, its token file.
"""

import asyncio
import importlib
import json
import stat
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
import spotipy

import src.integrations.spotify as spotify_module
from features.metrics.health import health_families
from features.spotify.search import (
    NO_RESULT,
    NO_TRACK,
    NOT_CONNECTED,
    PROMPT,
    TOO_SHORT,
    UNAVAILABLE,
    RecentSearches,
    limited,
    track_choices,
)
from src.core.health import HealthRegistry
from src.discord_ext.errors import is_expected, user_message
from src.integrations.spotify import (
    SpotifyLimited,
    SpotifyNotConnected,
    blocking_client,
    is_connected,
    is_spotify_outage,
    run_spotify,
    spotify_for,
)


class FakeSpotify:
    """Stands in for the spotipy client; records which thread ran each call."""

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.threads: list[str] = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def track(self, track_id, market=None):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.threads.append(threading.current_thread().name)
        time.sleep(self.delay)  # what spotipy does: a blocking HTTP round trip
        with self._lock:
            self.active -= 1
        return {"id": track_id, "market": market}


@pytest.fixture
def fake_sp(monkeypatch):
    fake = FakeSpotify(delay=0.05)
    monkeypatch.setattr(spotify_module, "blocking_client", lambda guild_id: fake)
    return fake


def test_calls_run_on_the_spotify_worker(fake_sp):
    async def main():
        return await spotify_for("1").track("t1", market="FR"), threading.current_thread().name

    result, loop_thread = asyncio.run(main())
    assert result == {"id": "t1", "market": "FR"}
    assert fake_sp.threads and fake_sp.threads[0].startswith("spotify")
    assert fake_sp.threads[0] != loop_thread


def test_event_loop_keeps_running_during_a_slow_call(fake_sp):
    fake_sp.delay = 0.3
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    async def main():
        task = asyncio.create_task(ticker())
        await spotify_for("1").track("slow")
        task.cancel()

    asyncio.run(main())
    assert ticks >= 10  # the loop was not frozen for the 0.3 s call


def test_calls_are_serialized(fake_sp):
    async def main():
        await asyncio.gather(*(spotify_for("1").track(f"t{i}") for i in range(4)))

    asyncio.run(main())
    assert fake_sp.max_active == 1  # no two spotipy calls race on the token refresh


def test_errors_propagate():
    def boom():
        raise requests.exceptions.ConnectionError("no route")

    with pytest.raises(requests.exceptions.ConnectionError):
        asyncio.run(run_spotify(boom))


def test_transport_errors_are_part_of_spotify_errors():
    assert issubclass(requests.exceptions.Timeout, spotify_module.SPOTIFY_ERRORS)
    assert not issubclass(requests.exceptions.ConnectionError, ConnectionError)


# ── Autocomplete ────────────────────────────────────────────────────────


def item(name: str, artist: str = "Artist", album: str = "Album") -> dict:
    return {
        "name": name,
        "uri": f"spotify:track:{name}",
        "artists": [{"name": artist}],
        "album": {"name": album},
    }


def test_track_choices_formatting():
    assert track_choices([]) == [{"name": NO_RESULT, "value": NO_TRACK}]
    choices = track_choices([item("Song"), item("x" * 200)])
    assert choices[0] == {"name": "Artist - Song (Album: Album)", "value": "spotify:track:Song"}
    assert len(choices[1]["name"]) == 100


@pytest.fixture
def spotify_common(store_config, monkeypatch):
    store_config({"config": {}, "servers": {}})
    sys.modules.pop("extensions.spotify._common", None)
    module = importlib.import_module("extensions.spotify._common")
    monkeypatch.setattr(module, "TYPING_PAUSE_SECONDS", 0.01)
    yield module
    sys.modules.pop("extensions.spotify._common", None)


def test_autocomplete_answers_in_time_even_when_spotify_is_slow(spotify_common, monkeypatch):
    class SlowApi:
        async def search(self, *args, **kwargs):
            await asyncio.sleep(1)
            return {"tracks": {"items": [item("late")]}}

    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: SlowApi())
    monkeypatch.setattr(spotify_common, "AUTOCOMPLETE_TIMEOUT_SECONDS", 0.05)
    choices = asyncio.run(spotify_common.autocomplete_track_choices("1", "late", "7"))
    assert choices == [{"name": UNAVAILABLE, "value": NO_TRACK}]


def test_autocomplete_results_and_prompt(spotify_common, monkeypatch):
    class Api:
        async def search(self, query, **kwargs):
            return {"tracks": {"items": [item(query)]}}

    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: Api())
    assert asyncio.run(spotify_common.autocomplete_track_choices("1", "", "7")) == [
        {"name": PROMPT, "value": NO_TRACK}
    ]
    choices = asyncio.run(spotify_common.autocomplete_track_choices("1", "hit", "7"))
    assert choices[0]["value"] == "spotify:track:hit"


def test_autocomplete_survives_spotify_errors(spotify_common, monkeypatch):
    class BrokenApi:
        async def search(self, *args, **kwargs):
            raise requests.exceptions.ReadTimeout("slow")

    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: BrokenApi())
    choices = asyncio.run(spotify_common.autocomplete_track_choices("1", "song", "7"))
    assert choices == [{"name": UNAVAILABLE, "value": NO_TRACK}]


class CountingApi:
    """Answers every search with one song, and keeps what was asked."""

    def __init__(self, error=None):
        self.asked: list[str] = []
        self.error = error

    async def search(self, query, **kwargs):
        self.asked.append(query)
        if self.error:
            raise self.error
        return {"tracks": {"items": [{**item(query), "id": query}]}}


async def test_only_what_a_member_stops_on_is_searched(spotify_common, monkeypatch):
    api = CountingApi()
    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: api)
    ask = spotify_common.autocomplete_track_choices
    *overtaken, last, other = await asyncio.gather(
        ask("1", "form", "7"),
        ask("1", "formi", "7"),
        ask("1", "formidable", "7"),
        ask("1", "papaoutai", "8"),
    )
    assert overtaken == [[], []]
    assert last[0]["value"] == "spotify:track:formidable"
    assert other[0]["value"] == "spotify:track:papaoutai"
    assert api.asked == ["formidable", "papaoutai"]
    assert spotify_common._typing == {}


async def test_erasing_the_text_drops_the_search_that_waited(spotify_common, monkeypatch):
    api = CountingApi()
    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: api)
    ask = spotify_common.autocomplete_track_choices
    waited, erased = await asyncio.gather(ask("1", "form", "7"), ask("1", "", "7"))
    assert waited == [] and erased[0]["name"] == PROMPT and api.asked == []


async def test_a_search_isnt_sent_for_nothing_or_twice(spotify_common, monkeypatch):
    api = CountingApi()
    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: api)
    ask = spotify_common.autocomplete_track_choices
    assert (await ask("1", " ", "7"))[0]["name"] == PROMPT  # Spotify answered 400
    assert (await ask("1", "fo ", "7"))[0]["name"] == TOO_SHORT
    assert api.asked == []
    first = await ask("1", "Formidable", "7")
    assert await ask("1", " formidable ", "8") == first and api.asked == ["Formidable"]
    await ask("2", "formidable", "7")  # another server's account
    assert len(api.asked) == 2


async def test_a_limited_picker_says_until_when(spotify_common, monkeypatch, caplog):
    api = CountingApi(SpotifyLimited(26350))
    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: api)
    now = datetime(2026, 12, 28, 11, 40, 50, tzinfo=UTC)
    monkeypatch.setattr(spotify_common.clock, "now", lambda: now)
    [choice] = await spotify_common.autocomplete_track_choices("1", "song", "7")
    assert choice == {"name": limited("20:00"), "value": NO_TRACK}
    assert caplog.records == []


def test_recent_searches_are_forgotten():
    now = 0.0
    recent = RecentSearches(ttl=timedelta(seconds=10), max_searches=2, now=lambda: now)
    recent.add("1", "a", [{"id": "A"}])
    assert recent.track("1", "spotify:track:A") == recent.track("1", "A") == {"id": "A"}
    assert recent.track("2", "A") is None and recent.track("1", NO_TRACK) is None
    recent.add("1", "b", [])
    recent.add("1", "c", [{"id": "C"}])
    assert recent.search("1", "a") is None and recent.search("1", "b") == []
    now = 10.0
    assert recent.search("1", "c") is None and recent.track("1", "C") is None


BLOCKING_CLIENT = "src.integrations.spotify.blocking_client"


def blocking_client_uses(source: str) -> list[int]:
    """Lines that import or use the synchronous client, under any alias."""
    import ast

    from source_scan import Imports

    tree = ast.parse(source)
    imports = Imports(tree)
    lines = [line for line, module in imports.modules if module == BLOCKING_CLIENT]
    for node in ast.walk(tree):
        name = imports.resolve(node) if isinstance(node, ast.Attribute) else None
        if name and (name == BLOCKING_CLIENT or name.startswith(BLOCKING_CLIENT + ".")):
            lines.append(node.lineno)
    return sorted(set(lines))


def test_nothing_on_an_event_loop_calls_the_blocking_client():
    """Extensions, features and the dashboard go through spotify_for, never blocking_client."""
    from source_scan import python_files, rel

    offenders = [
        f"{rel(path)}:{line}"
        for path in python_files("extensions", "features", "src/webui", "src/discord_ext")
        for line in blocking_client_uses(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], (
        "spotipy blocks: go through spotify_for (a thread), never blocking_client"
    )


@pytest.mark.parametrize(
    "source",
    [
        "from src.integrations.spotify import blocking_client",
        "from src.integrations.spotify import blocking_client as client",
        "import src.integrations.spotify as s\ns.blocking_client('1').track('x')",
        "from src.integrations import spotify\nspotify.blocking_client('1').track('x')",
    ],
)
def test_the_scan_sees_the_client_under_any_name(source):
    assert blocking_client_uses(source)


# ── One account per server (P36) ────────────────────────────────────────


def app(client_id):
    return {"spotifyClientId": client_id, "spotifyClientSecret": "x"}  # pragma: allowlist secret


@pytest.fixture
def two_servers(store_config, tmp_path, monkeypatch):
    """Server 1 has its app and a connected account; server 2 only its app."""
    store_config(
        {
            "config": {},
            "servers": {
                "1": {"moduleSpotify": app("app-1")},
                "2": {"moduleSpotify": app("app-2")},
                "3": {"moduleSpotify": {"enabled": True}},
            },
        }
    )
    monkeypatch.setattr(spotify_module, "TOKEN_DIR", tmp_path / "spotify")
    spotify_module._AccountFile(spotify_module.token_path("1")).save_token_to_cache(
        {"access_token": "a", "refresh_token": "r", "expires_at": 4102444800, "scope": "x"}
    )
    yield tmp_path / "spotify"
    for guild in ("1", "2", "3"):
        spotify_module.reset_client(guild)


def test_each_server_has_its_own_client_app_and_token(two_servers):
    one = blocking_client("1")
    assert one is blocking_client("1")
    assert one.auth_manager.client_id == "app-1"
    assert one.auth_manager.cache_handler.path == two_servers / "1.json"
    assert blocking_client("2").auth_manager.client_id == "app-2"
    assert (is_connected("1"), is_connected("2"), is_connected("3")) == (True, False, False)


def test_the_token_file_is_the_bots_alone(two_servers):
    path = two_servers / "1.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text())["refresh_token"] == "r"


def test_a_server_without_an_account_is_refused_rather_than_prompted(two_servers):
    """spotipy, with no token, reads a code from stdin: the worker would hang for good."""
    with pytest.raises(SpotifyNotConnected):
        asyncio.run(spotify_for("2").current_user())
    with pytest.raises(SpotifyNotConnected):
        asyncio.run(spotify_for("3").current_user())  # no app either


def test_changed_credentials_build_a_new_client(two_servers, store_config):
    before = blocking_client("1")
    store_config(
        {
            "config": {},
            "servers": {"1": {"moduleSpotify": app("new")}},
        }
    )
    after = blocking_client("1")
    assert after is not before and after.auth_manager.client_id == "new"


def test_a_member_is_told_who_connects_it():
    message = user_message(SpotifyNotConnected(), "ref")
    assert "administrateur" in message and "ref" not in message


def test_autocomplete_says_the_server_isnt_connected(spotify_common, monkeypatch):
    class Api:
        async def search(self, *args, **kwargs):
            raise SpotifyNotConnected()

    monkeypatch.setattr(spotify_common, "spotify_for", lambda guild_id: Api())
    choices = asyncio.run(spotify_common.autocomplete_track_choices("2", "song", "7"))
    assert choices == [{"name": NOT_CONNECTED, "value": NO_TRACK}]


# ── A limit is one server's (P55) ───────────────────────────────────────


@pytest.fixture
def api(two_servers, monkeypatch):
    """Spotify on a local port, servers 1 and 2 connected; ``answers`` maps an app to its reply."""
    monkeypatch.setattr(spotify_module, "_limited_until", {})
    scope = spotify_module.SPOTIFY_SCOPE
    token = {"refresh_token": "r", "expires_at": 4102444800, "scope": scope}

    class Api:
        # By access token: (status, headers), else the track asked for.
        answers: dict[str, tuple[int, dict[str, str]]] = {}
        asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 — the library's name
            server = self.headers["Authorization"].removeprefix("Bearer ")
            Api.asked.append(server)
            status, headers = Api.answers.get(server, (200, {}))
            body = json.dumps({"id": "t"} if status == 200 else {"error": {}}).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(body))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for guild in ("1", "2"):
        spotify_module._AccountFile(spotify_module.token_path(guild)).save_token_to_cache(
            {**token, "access_token": f"server-{guild}"}
        )
        client = blocking_client(guild)
        client.prefix = f"http://127.0.0.1:{server.server_port}/"
        client._session.trust_env = False  # no proxy from the environment
    yield Api
    server.shutdown()
    server.server_close()


async def test_a_limited_server_doesnt_hold_the_others_back(api):
    """spotipy slept on the thread every server shares, for as long as Spotify asked."""
    api.answers["server-1"] = (429, {"Retry-After": "20"})
    started = time.monotonic()
    limited, track = await asyncio.gather(
        spotify_for("1").track("t"), spotify_for("2").track("t"), return_exceptions=True
    )
    assert time.monotonic() - started < 5
    assert isinstance(limited, SpotifyLimited) and limited.retry_in == 20
    assert track == {"id": "t"}


async def test_nothing_is_sent_until_the_limit_ends(api, monkeypatch):
    api.answers["server-1"] = (429, {"Retry-After": "20"})
    with pytest.raises(SpotifyLimited):
        await spotify_for("1").track("t")
    api.answers.clear()
    with pytest.raises(SpotifyLimited) as refused:
        await spotify_for("1").track("t")
    assert 0 < refused.value.retry_in <= 20 and api.asked == ["server-1"]
    ends = time.monotonic() + 21
    monkeypatch.setattr(spotify_module.time, "monotonic", lambda: ends)
    assert await spotify_for("1").track("t") == {"id": "t"}


@pytest.mark.parametrize("headers", [{}, {"Retry-After": "soon"}])
async def test_a_limit_without_its_length_lasts_half_a_minute(api, headers):
    api.answers["server-1"] = (429, headers)
    with pytest.raises(SpotifyLimited) as limited:
        await spotify_for("1").track("t")
    assert limited.value.retry_in == spotify_module.DEFAULT_PAUSE


async def test_a_spotify_failure_is_raised_at_once_as_what_it_is(api):
    """With its retries only counted down to 0, spotipy called every 5xx a 429."""
    api.answers["server-1"] = (503, {"Retry-After": "20"})
    with pytest.raises(spotipy.SpotifyException) as failure:
        await spotify_for("1").track("t")
    assert failure.value.http_status == 503 and is_spotify_outage(failure.value)
    api.answers.clear()
    assert await spotify_for("1").track("t") == {"id": "t"}  # no pause for that
    assert api.asked == ["server-1"] * 2


async def test_calls_are_counted_by_what_came_of_them(api, monkeypatch):
    counted = HealthRegistry()
    monkeypatch.setattr(spotify_module, "health", counted)
    await spotify_for("1").track("t")
    api.answers["server-1"] = (503, {})
    with pytest.raises(spotipy.SpotifyException):
        await spotify_for("1").track("t")
    api.answers["server-1"] = (429, {"Retry-After": "20"})
    for _ in range(2):  # the second isn't sent
        with pytest.raises(SpotifyLimited):
            await spotify_for("1").track("t")
    monkeypatch.setattr(blocking_client("2"), "prefix", "http://127.0.0.1:1/")
    with pytest.raises(requests.exceptions.RequestException):
        await spotify_for("2").track("t")
    assert counted.snapshot().spotify_calls == {
        ("1", "track", "2xx"): 1,
        ("1", "track", "5xx"): 1,
        ("1", "track", "limited"): 1,
        ("2", "track", "error"): 1,
    }
    exported = {
        tuple(sample.labels.values()): sample.value
        for family in health_families(counted.snapshot())
        for sample in family.samples
        if sample.name == "michel_spotify_calls_total"
    }
    assert exported == counted.snapshot().spotify_calls


def test_a_token_refresh_has_a_timeout(two_servers):
    """It had none: Spotify's accounts service not answering held the worker for good."""
    assert blocking_client("1").auth_manager.requests_timeout == spotify_module.REQUEST_TIMEOUT


def test_a_member_is_told_when_to_try_again(monkeypatch):
    limited = SpotifyLimited(180)
    assert is_expected(limited) and is_spotify_outage(limited)
    message = user_message(limited, "ref")
    assert "Spotify" in message and "réessaie <t:" in message and "ref" not in message
    assert "try again <t:" in user_message(limited, "ref", french=False)


# ── What is stored of a song ────────────────────────────────────────────


def test_a_song_is_stored_the_same_from_a_listing_and_from_a_search():
    track = {**item("Song"), "id": "t", "duration_ms": 1000, "external_ids": {"isrc": "fr1"}}
    row = {"track": track, "added_by": {"id": "sp"}, "added_at": "2026-12-01T00:00:00Z"}
    listed = spotify_module.spotifymongoformat(row, spotify2discord={"sp": 7})
    assert listed["added_by"] == "7" and listed["added_at"] == "2026-12-01T00:00:00Z"
    assert spotify_module.spotifymongoformat(row, spotify2discord={})["added_by"] == "sp"
    found = spotify_module.spotifymongoformat(track, "9", spotify2discord={"sp": 7})
    assert found["added_by"] == "9" and found["isrc"] == "FR1"
    both = {k: v for k, v in listed.items() if k not in ("added_by", "added_at")}
    assert both.items() <= found.items()
