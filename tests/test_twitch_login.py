"""The bot's Twitch login, through the real twitchAPI client against a local server."""

import asyncio
import json
import stat

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from discord_fakes import FakeBot, FakeUser

from src.core.dashboard_links import dashboard_link
from src.discord_ext.twitch_login import tell_twitch_login_ended
from src.integrations import twitch_auth


class Auth:
    """Twitch's auth server: ``good`` access tokens, and what a refresh answers."""

    def __init__(self):
        self.good = {"tok"}
        self.refresh = (200, {"access_token": "new", "refresh_token": "ref2"})
        self.refreshes: list[str] = []
        self.on_refresh = lambda: None

    async def validate(self, request: web.Request) -> web.Response:
        if request.headers["Authorization"].removeprefix("OAuth ") not in self.good:
            return web.json_response({"status": 401, "message": "invalid access token"}, status=401)
        return web.json_response(
            {
                "client_id": "app",
                "login": "michel",
                "user_id": "1",
                "scopes": [s.value for s in twitch_auth.SCOPES],
            }
        )

    async def token(self, request: web.Request) -> web.Response:
        form = await request.post()
        self.refreshes.append(str(form["refresh_token"]))
        self.on_refresh()
        status, body = self.refresh
        return web.json_response(body, status=status)


DEAD = (400, {"status": 400, "message": "Invalid refresh token"})


@pytest.fixture
def token_file(tmp_path, monkeypatch):
    path = tmp_path / "data" / "twitchcreds.json"
    monkeypatch.setattr(twitch_auth, "TOKEN_PATH", path)
    return path


@pytest.fixture
async def twitch(token_file):
    """``(client, auth)``, the client being logged in to the local server."""
    auth = Auth()
    app = web.Application()
    app.router.add_get("/validate", auth.validate)
    app.router.add_post("/token", auth.token)
    server = TestServer(app)
    await server.start_server()
    client = await twitch_auth.BotTwitch(
        "app", "x", authenticate_app=False, auth_base_url=str(server.make_url("/"))
    )
    yield client, auth
    await client.close()
    await server.close()


async def test_a_good_login_is_used_as_it_is(twitch, token_file):
    client, auth = twitch
    twitch_auth.save_tokens("tok", "ref")
    await twitch_auth.bind_account(client)
    assert client.get_user_auth_token() == "tok" and auth.refreshes == []


async def test_an_expired_token_is_refreshed_and_kept_private(twitch, token_file):
    client, auth = twitch
    auth.good = {"new"}
    twitch_auth.save_tokens("old", "ref")
    await twitch_auth.bind_account(client)
    assert json.loads(token_file.read_text()) == {"token": "new", "refresh": "ref2"}
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600


async def test_without_an_account_nothing_ended(twitch, token_file):
    with pytest.raises(twitch_auth.TwitchNotConnected, match="réglages globaux") as caught:
        await twitch_auth.bind_account(twitch[0])
    assert not caught.value.ended


async def test_a_login_twitch_ended_is_remembered_and_not_tried_again(twitch, token_file):
    client, auth = twitch
    auth.good, auth.refresh = set(), DEAD
    twitch_auth.save_tokens("old", "ref")
    for _ in range(3):
        with pytest.raises(twitch_auth.TwitchNotConnected) as caught:
            await twitch_auth.bind_account(client)
        assert caught.value.ended
    assert auth.refreshes == ["ref"]
    status = await twitch_auth.account_status()
    assert status["connected"] is False and status["ended_at"]

    twitch_auth.save_tokens("tok", "ref3")  # connected again from the dashboard
    auth.good = {"tok"}
    await twitch_auth.bind_account(client)


@pytest.mark.parametrize(
    "answer", [(503, {"status": 503, "message": "down"}), (500, {"message": "oops"})]
)
async def test_an_outage_is_not_an_ended_login(twitch, token_file, answer):
    """twitchAPI's own helper took any failure for a missing login."""
    client, auth = twitch
    auth.good, auth.refresh = set(), answer
    twitch_auth.save_tokens("old", "ref")
    with pytest.raises(Exception) as caught:  # noqa: PT011 - whatever the library raises
        await twitch_auth.bind_account(client)
    assert not isinstance(caught.value, twitch_auth.TwitchNotConnected)
    assert json.loads(token_file.read_text()) == {"token": "old", "refresh": "ref"}


async def test_a_wrong_application_is_not_an_ended_login(twitch, token_file):
    client, auth = twitch
    auth.good, auth.refresh = set(), (400, {"status": 400, "message": "invalid client"})
    twitch_auth.save_tokens("old", "ref")
    with pytest.raises(twitch_auth.TwitchNotConnected) as caught:
        await twitch_auth.bind_account(client)
    assert not caught.value.ended and "ended_at" not in json.loads(token_file.read_text())


async def test_a_login_replaced_meanwhile_is_used(twitch, token_file):
    """Twitch and Streamlabs share the file: the other one may have just refreshed it."""
    client, auth = twitch
    auth.refresh = DEAD
    twitch_auth.save_tokens("old", "ref")
    auth.on_refresh = lambda: twitch_auth.save_tokens("tok", "ref2")
    await twitch_auth.bind_account(client)
    assert client.get_user_auth_token() == "tok"
    assert json.loads(token_file.read_text()) == {"token": "tok", "refresh": "ref2"}


# --- While the bot runs ---------------------------------------------------------------


async def logged_in(client, auth):
    twitch_auth.save_tokens("tok", "ref")
    await twitch_auth.bind_account(client)
    auth.good = set()  # the access token ends, as it does every few hours


async def test_an_outage_during_a_refresh_doesnt_hang_the_next_one(twitch, token_file):
    """twitchAPI kept its lock when a refresh failed: every later call waited for ever."""
    client, auth = twitch
    await logged_in(client, auth)
    auth.refresh = (503, {"status": 503, "message": "down"})
    with pytest.raises(KeyError):  # what the library makes of it
        await client.refresh_used_token()
    assert "ended_at" not in json.loads(token_file.read_text())

    auth.refresh = (200, {"access_token": "new", "refresh_token": "ref2"})
    await asyncio.wait_for(client.refresh_used_token(), timeout=2)
    assert client.get_user_auth_token() == "new"
    assert json.loads(token_file.read_text()) == {"token": "new", "refresh": "ref2"}


async def test_a_login_ended_while_running_is_noticed(twitch, token_file):
    client, auth = twitch
    await logged_in(client, auth)
    auth.refresh = DEAD
    for _ in range(2):
        with pytest.raises(twitch_auth.TwitchNotConnected) as caught:
            await asyncio.wait_for(client.get_refreshed_user_auth_token(), timeout=2)
        assert caught.value.ended
    assert json.loads(token_file.read_text())["ended_at"]


async def test_a_login_replaced_while_running_is_taken_over(twitch, token_file):
    client, auth = twitch
    await logged_in(client, auth)
    auth.refresh = DEAD
    twitch_auth.save_tokens("theirs", "ref2")
    assert await client.get_refreshed_user_auth_token() == "theirs"
    assert json.loads(token_file.read_text()) == {"token": "theirs", "refresh": "ref2"}


async def test_an_app_token_refresh_that_failed_can_be_tried_again(twitch, monkeypatch):
    client, _ = twitch
    failures = [ConnectionError("down")]

    async def generate():
        if failures:
            raise failures.pop()

    monkeypatch.setattr(client, "_generate_app_token", generate)
    with pytest.raises(ConnectionError):
        await client._refresh_app_token()
    await asyncio.wait_for(client._refresh_app_token(), timeout=2)


# --- The private message ---------------------------------------------------------------


@pytest.fixture
def bot(store_config, token_file):
    store_config(
        {
            "config": {
                "discord": {"ownerId": "5"},
                "webui": {
                    "enabled": True,
                    "baseUrl": "https://michel.example",
                    "developerUserIds": ["6"],
                },
            },
            "servers": {},
        }
    )
    bot = FakeBot()
    bot.users = {5: FakeUser(5), 6: FakeUser(6)}
    token_file.parent.mkdir()
    token_file.write_text(json.dumps({"token": "t", "refresh": "r", "ended_at": 1}))
    return bot


async def test_the_owner_is_told_once(bot):
    await tell_twitch_login_ended(bot)
    await tell_twitch_login_ended(bot)
    (sent,) = bot.users[5].dm_kwargs
    assert sent["embeds"][0].title == "🔌 Twitch est déconnecté"
    assert sent["components"][0].url == "https://michel.example/#/global?section=twitch"
    assert bot.users[6].dm_kwargs == []


async def test_without_an_owner_the_developers_are_told(bot, store_config):
    store_config({"config": {"webui": {"developerUserIds": ["6"]}}, "servers": {}})
    await tell_twitch_login_ended(bot)
    (sent,) = bot.users[6].dm_kwargs
    assert sent["components"] is None  # no dashboard address: no button


async def test_a_message_that_failed_is_sent_next_time(bot):
    owner = bot.users.pop(5)  # Discord didn't give the account
    await tell_twitch_login_ended(bot)
    bot.users[5] = owner
    await tell_twitch_login_ended(bot)
    assert len(owner.dm_kwargs) == 1


async def test_closed_private_messages_are_not_tried_again(bot, token_file):
    bot.users[5].dms_closed = True
    await tell_twitch_login_ended(bot)
    assert json.loads(token_file.read_text())["told"] is True


async def test_a_working_login_says_nothing(bot):
    twitch_auth.save_tokens("t", "r")
    await tell_twitch_login_ended(bot)
    assert bot.users[5].dm_kwargs == []


def test_no_link_without_a_dashboard():
    assert dashboard_link({"webui": {"baseUrl": "https://m.example"}}, "#/global") == ""
    assert dashboard_link({"webui": {"enabled": True}}, "#/global") == ""
