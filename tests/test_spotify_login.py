"""A Spotify login ends after six months: noticed, said once, and started afresh (2026-12-07)."""

import importlib
import json
import sys
from types import SimpleNamespace

import pytest
import requests
from discord_fakes import FakeBot, FakeChannel, FakeGuild

import src.integrations.spotify as spotify
from src.webui.public_links import module_page_url

NOW = 1_800_000_000
DAY = 86_400
APP = {"spotifyClientId": "id", "spotifyClientSecret": "x"}  # pragma: allowlist secret


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(t=NOW)
    monkeypatch.setattr(spotify.time, "time", lambda: now.t)
    return now


@pytest.fixture
def login(store_config, tmp_path, monkeypatch, clock):
    """Server 1's token file: ``login(**fields)`` writes it, ``login.read()`` reads it."""
    store_config(
        {
            "config": {"webui": {"enabled": True, "baseUrl": "https://michel.example/"}},
            "servers": {"1": {"moduleSpotify": {"enabled": True, "spotifyChannelId": "10", **APP}}},
        }
    )
    monkeypatch.setattr(spotify, "TOKEN_DIR", tmp_path / "spotify")
    path = spotify.token_path("1")

    def write(**fields):
        path.parent.mkdir(exist_ok=True)
        token = {
            "access_token": "a",
            "refresh_token": "r",
            "expires_at": NOW - 10,
            "scope": spotify.SPOTIFY_SCOPE,
        }
        path.write_text(json.dumps({**token, **fields}), encoding="utf-8")

    write.read = lambda: json.loads(path.read_text(encoding="utf-8"))  # type: ignore[attr-defined]
    yield write
    spotify.reset_client("1")


def answer(monkeypatch, status, payload):
    """Spotify's token endpoint answers this; returns the calls it got."""
    calls = []

    def post(self, url, data=None, **kwargs):
        calls.append(data)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(payload).encode()
        return response

    monkeypatch.setattr(requests.Session, "post", post)
    return calls


ENDED = {"error": "invalid_grant", "error_description": "Refresh token expired"}


async def test_an_ended_login_counts_as_not_connected_and_isnt_tried_again(login, monkeypatch):
    login(authorized_at=NOW - 180 * DAY)
    calls = answer(monkeypatch, 400, ENDED)
    assert spotify.is_connected("1")

    for _ in range(3):
        with pytest.raises(spotify.SpotifyNotConnected):
            await spotify.spotify_for("1").current_user()

    assert len(calls) == 1
    assert not spotify.is_connected("1")
    assert spotify.get_token_status("1") == {
        "configured": True,
        "authorized": False,
        "rejected_at": NOW,
    }


async def test_another_refusal_doesnt_end_the_login(login, monkeypatch):
    """A wrong client secret is for the admin to fix in the settings."""
    login()
    answer(monkeypatch, 400, {"error": "invalid_client"})
    with pytest.raises(spotify.SpotifyOauthError):
        await spotify.spotify_for("1").current_user()
    assert spotify.is_connected("1")


async def test_a_refresh_keeps_what_is_known_of_the_login(login, monkeypatch):
    login(authorized_at=NOW - 170 * DAY, notices=["expiring"])
    answer(monkeypatch, 200, {"access_token": "b", "expires_in": 3600})
    await spotify.run_spotify(
        lambda: spotify.blocking_client("1").auth_manager.get_access_token(as_dict=False)
    )
    token = login.read()
    assert (token["access_token"], token["refresh_token"]) == ("b", "r")
    assert (token["authorized_at"], token["notices"]) == (NOW - 170 * DAY, ["expiring"])


async def test_connecting_again_starts_afresh(login, monkeypatch):
    login(authorized_at=NOW - 180 * DAY, rejected_at=NOW - DAY, notices=["expiring", "rejected"])
    answer(monkeypatch, 200, {"access_token": "b", "refresh_token": "r2", "expires_in": 3600})
    oauth = spotify.build_oauth("1", new_login=True)
    await spotify.run_spotify(oauth.get_access_token, code="c", as_dict=False, check_cache=False)

    token = login.read()
    assert token["authorized_at"] == NOW and token["refresh_token"] == "r2"
    assert "rejected_at" not in token and "notices" not in token
    assert spotify.is_connected("1") and spotify.due_login_notice("1") is None
    assert spotify.get_token_status("1")["login_expires_at"] == NOW + 180 * DAY


def test_the_notice_comes_two_weeks_before_the_end(login, clock):
    login(authorized_at=NOW)
    clock.t = NOW + 166 * DAY - 1
    assert spotify.due_login_notice("1") is None
    clock.t = NOW + 166 * DAY
    assert spotify.due_login_notice("1") == spotify.LoginNotice("expiring", NOW + 180 * DAY)


def test_a_login_older_than_the_record_has_no_known_end(login):
    login()
    assert spotify.due_login_notice("1") is None
    assert spotify.get_token_status("1")["login_expires_at"] is None


# --- The task ------------------------------------------------------------------------


@pytest.fixture
def watcher(login):
    """The extension's login watcher, with server 1's Spotify channel."""

    def forget():
        for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
            del sys.modules[name]

    forget()
    account = importlib.import_module("extensions.spotify.account")
    channel = FakeChannel(10, "musique")
    guild = FakeGuild(1)
    guild.add_channel(channel)
    channel.guild = guild
    ext = object.__new__(account.AccountMixin)
    ext.bot = FakeBot(guild)

    async def check():
        await account.AccountMixin.check_login.callback(ext)

    yield SimpleNamespace(check=check, channel=channel)
    forget()


@pytest.mark.parametrize(
    ("fields", "title"),
    [
        ({"authorized_at": NOW - 170 * DAY}, "⏳ Spotify sera bientôt déconnecté"),
        ({"rejected_at": NOW - 60}, "🔌 Spotify est déconnecté"),
    ],
)
async def test_the_server_is_told_once(login, watcher, fields, title):
    login(**fields)
    await watcher.check()
    await watcher.check()

    (message,) = watcher.channel.sent
    sent = message.sent_with
    assert sent["embeds"][0].title == title
    assert sent["components"][0].url == "https://michel.example/#/module/1/moduleSpotify"


async def test_both_notices_are_sent_in_turn(login, watcher):
    login(authorized_at=NOW - 170 * DAY)
    await watcher.check()
    login(**{**login.read(), "rejected_at": NOW})
    await watcher.check()
    assert len(watcher.channel.sent) == 2


async def test_a_notice_that_failed_is_sent_at_the_next_run(login, watcher, monkeypatch):
    login(rejected_at=NOW)
    send = watcher.channel.send

    async def failing(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(watcher.channel, "send", failing)
    await watcher.check()
    monkeypatch.setattr(watcher.channel, "send", send)
    await watcher.check()
    assert len(watcher.channel.sent) == 1


async def test_a_working_login_says_nothing(login, watcher):
    login(authorized_at=NOW - DAY)
    await watcher.check()
    assert watcher.channel.untouched


def test_the_module_page_has_no_link_without_a_dashboard():
    on = {"webui": {"enabled": True, "baseUrl": "https://m.example/"}}
    assert module_page_url(on, "1", "moduleX") == "https://m.example/#/module/1/moduleX"
    assert module_page_url({"webui": {"baseUrl": "https://m.example"}}, "1", "moduleX") == ""
    assert module_page_url({}, "1", "moduleX") == ""
