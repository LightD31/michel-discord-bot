"""« Mon espace », P47: ZUnivers and Spotify reminders, my suggestions, my giveaways.

The routes reach the extensions' own methods (``extension_method``), so each test
wires the real method of a bare extension, with its storage in memory.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from discord_fakes import bare_extension
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webui_fakes import FakeWebUI, member_session

import extensions.giveaway as giveaway_ext
import extensions.spotify.member as spotify_member
import extensions.zunivers.member as zunivers_member
import src.webui.routes.me_modules as routes
from extensions.giveaway import GiveawayExtension
from extensions.spotify import SpotifyExtension
from extensions.zunivers import ZuniversExtension
from features.coloc.models import ReminderCollection
from features.giveaway import Giveaway
from features.suggestions import Suggestion
from features.zerator247 import Cycle, RequestSubscription
from src.core import clock
from src.webui import member_space

GUILD = "1"
ME = "42"
BASE = f"/api/me/servers/{GUILD}"


def client(ctx: FakeWebUI) -> TestClient:
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def member_ctx(member_of=(GUILD,)) -> FakeWebUI:
    return FakeWebUI(session=member_session(ME, [{"id": GUILD}]), member_of=member_of)


def on(store_config, *modules, **settings):
    store_config(
        {"servers": {GUILD: {m: {"enabled": True, **settings.get(m, {})} for m in modules}}}
    )


# ── ZUnivers ───────────────────────────────────────────────────────────


class MemoryStorage:
    def __init__(self):
        self.saves = 0

    async def save_reminders(self, reminders):
        self.saves += 1


class MemoryRequests:
    saved: dict[str, RequestSubscription] = {}

    def __init__(self, guild_id):
        pass

    async def save(self, subscription):
        MemoryRequests.saved[subscription.user_id] = subscription

    async def delete(self, user_id):
        return MemoryRequests.saved.pop(user_id, None) is not None


@pytest.fixture
def zunivers(store_config, monkeypatch):
    on(
        store_config,
        "moduleZunivers",
        moduleZunivers={"zerator247Url": "https://247.example"},
    )
    state = SimpleNamespace(
        guild_id=GUILD,
        storage=MemoryStorage(),
        reminders=ReminderCollection(),
        request_subscriptions={},
    )

    async def state_of(guild_id):
        return state

    ext = bare_extension(ZuniversExtension, None, _state=state_of)
    MemoryRequests.saved = {}
    monkeypatch.setattr(zunivers_member, "RequestReminderRepository", MemoryRequests)
    monkeypatch.setattr(zunivers_member, "ninja_config", lambda: {"webUrl": "https://ninja.ex"})

    async def strategies():
        return [SimpleNamespace(id="eco", label="Économe")]

    monkeypatch.setattr(zunivers_member, "ninja_strategies", strategies)
    ends = clock.now() + timedelta(minutes=30)

    class Client:
        def __init__(self, site):
            assert site == "https://247.example"

        async def get_cycle(self):
            return Cycle("idle", ends - timedelta(seconds=1800), 1800.0, 600, 300, 60, "poll")

    monkeypatch.setattr(zunivers_member, "Zerator247Client", Client)
    ctx = member_ctx()
    for name in (
        "member_settings",
        "add_member_reminder",
        "remove_member_reminder",
        "set_member_ninja",
        "set_member_requests",
        "remove_member_requests",
    ):
        ctx.extension_methods[("moduleZunivers", name)] = getattr(ext, name)
    return client(ctx), state


def test_my_journa_reminders_added_listed_and_removed(zunivers):
    http, state = zunivers
    added = http.post(f"{BASE}/zunivers/reminders", json={"hour": 20, "minute": 5, "type": "BOTH"})
    assert added.json() == {"time": "20:05"}
    # Asked twice: one reminder per type all the same.
    http.post(f"{BASE}/zunivers/reminders", json={"hour": 20, "minute": 5, "type": "NORMAL"})
    data = http.get(f"{BASE}/zunivers").json()
    assert [(r["time"], r["type"]) for r in data["reminders"]] == [
        ("20:05", "HARDCORE"),
        ("20:05", "NORMAL"),
    ]
    at = data["reminders"][0]["at"]
    kind = data["reminders"][0]["type"]
    gone = http.delete(f"{BASE}/zunivers/reminders", params={"at": at, "type": kind})
    assert gone.status_code == 200
    again = http.delete(f"{BASE}/zunivers/reminders", params={"at": at, "type": kind})
    assert again.status_code == 404
    assert len(state.reminders.get_user_reminders(ME)) == 1
    assert state.storage.saves == 3


def test_the_ninja_link_and_its_strategy(zunivers):
    http, state = zunivers
    refused = http.put(f"{BASE}/zunivers/ninja", json={"enabled": True, "strategy": "folle"})
    assert refused.status_code == 422 and "Économe" in refused.json()["detail"]
    assert not state.reminders.wants_ninja_link(ME)
    assert (
        http.put(f"{BASE}/zunivers/ninja", json={"enabled": True, "strategy": "eco"}).status_code
        == 200
    )
    ninja = http.get(f"{BASE}/zunivers").json()["ninja"]
    assert ninja == {
        "available": True,
        "enabled": True,
        "strategy": "eco",
        "strategies": [{"id": "eco", "label": "Économe"}],
    }


def test_the_247_hours_and_when_the_next_window_opens(zunivers):
    http, state = zunivers
    half = http.put(f"{BASE}/zunivers/requests", json={"start": 9})
    assert half.status_code == 422  # the start without the end
    assert http.put(f"{BASE}/zunivers/requests", json={"start": 9, "end": 23}).json() == {
        "hours": "entre 9h et 23h"
    }
    requests = http.get(f"{BASE}/zunivers").json()["requests"]
    assert requests["subscribed"] and (requests["start"], requests["end"]) == (9, 23)
    assert requests["status"].startswith("Les prochaines requêtes ouvrent à ")
    assert "<t:" not in requests["status"]  # plain text on the web
    assert http.delete(f"{BASE}/zunivers/requests").status_code == 200
    assert MemoryRequests.saved == {} and state.request_subscriptions == {}


def test_no_247_site_no_subscription(zunivers, store_config):
    http, state = zunivers
    on(store_config, "moduleZunivers")
    refused = http.put(f"{BASE}/zunivers/requests", json={})
    assert refused.status_code == 409 and MemoryRequests.saved == {}
    assert http.get(f"{BASE}/zunivers").json()["requests"]["available"] is False


# ── Spotify ────────────────────────────────────────────────────────────


@pytest.fixture
def spotify(store_config, monkeypatch):
    on(store_config, "moduleSpotify")
    server = SimpleNamespace(daily_vote=True, reminders={})
    saves = []

    async def ensure_state(s):
        pass

    async def save_reminders(s):
        saves.append({k: set(v) for k, v in s.reminders.items()})

    ext = bare_extension(
        SpotifyExtension, None, ensure_state=ensure_state, save_reminders=save_reminders
    )
    monkeypatch.setattr(spotify_member, "SERVERS", {GUILD: server})
    ctx = member_ctx()
    for name in (
        "member_vote_reminders",
        "add_member_vote_reminder",
        "remove_member_vote_reminder",
    ):
        ctx.extension_methods[("moduleSpotify", name)] = getattr(ext, name)
    return client(ctx), server, saves


def test_my_vote_reminder_added_and_removed(spotify):
    http, server, saves = spotify
    server.reminders[clock.now() + timedelta(hours=3)] = {7}  # someone else's
    assert http.post(f"{BASE}/spotify/reminders", json={"hour": 18, "minute": 0}).json() == {
        "time": "18:00"
    }
    data = http.get(f"{BASE}/spotify").json()
    assert data["dailyVote"] and [r["time"] for r in data["reminders"]] == ["18:00"]
    at = data["reminders"][0]["at"]
    assert http.delete(f"{BASE}/spotify/reminders", params={"at": at}).status_code == 200
    assert http.delete(f"{BASE}/spotify/reminders", params={"at": at}).status_code == 404
    assert [set().union(*s.values()) for s in saves] == [{7, 42}, {7}]


def test_no_daily_vote_no_reminder(spotify):
    http, server, saves = spotify
    server.daily_vote = False
    refused = http.post(f"{BASE}/spotify/reminders", json={"hour": 18, "minute": 0})
    assert refused.status_code == 409 and "Vote quotidien" in refused.json()["detail"]
    assert saves == [] and server.reminders == {}


# ── Giveaways and suggestions ──────────────────────────────────────────

NOW = datetime(2026, 11, 29, 12, tzinfo=UTC)


def giveaway(message_id, **kw):
    return Giveaway(
        guild_id=GUILD,
        channel_id="5",
        message_id=message_id,
        host_id="3",
        prize=f"Lot {message_id}",
        **{"ends_at": NOW + timedelta(hours=1), **kw},
    )


class MemoryGiveaways:
    def __init__(self, *items):
        self.items = {g.message_id: g for g in items}

    async def remove_entrant(self, message_id, user_id, now):
        g = self.items.get(message_id)
        if g is None or g.drawn or g.ends_at <= now:
            return None
        before = g.model_copy(deep=True)
        g.entrants = [e for e in g.entrants if e != user_id]
        return before

    async def list_for_member(self, user_id, limit):
        return [g for g in self.items.values() if user_id in g.entrants + g.winners][:limit]


@pytest.fixture
def giveaways(store_config, monkeypatch):
    on(store_config, "moduleGiveaway")
    repo = MemoryGiveaways(
        giveaway("10", entrants=[ME, "7"]),
        giveaway("11", entrants=["7"]),
        giveaway("12", drawn=True, entrants=[ME], winners=[ME], ends_at=NOW - timedelta(days=1)),
    )
    refreshed = []
    ext = bare_extension(
        GiveawayExtension,
        None,
        _repo=lambda gid: repo,
        _refreshes=SimpleNamespace(request=lambda key, fn: refreshed.append(key)),
    )

    async def fetch_message(bot, g):
        return SimpleNamespace(id=int(g.message_id))

    monkeypatch.setattr(giveaway_ext, "fetch_message", fetch_message)
    monkeypatch.setattr(giveaway_ext.clock, "now", lambda: NOW)
    monkeypatch.setattr(member_space, "GiveawayRepository", lambda gid: repo)
    monkeypatch.setattr(member_space.clock, "now", lambda: NOW)
    ctx = member_ctx()
    ctx.extension_methods[("moduleGiveaway", "withdraw")] = ext.withdraw
    return client(ctx), repo, refreshed


@pytest.mark.usefixtures("giveaways")
def test_my_giveaways_open_and_won():
    mine = asyncio.run(member_space.giveaways(GUILD, ME))
    assert [(g["messageId"], g["open"], g["won"]) for g in mine] == [
        ("10", True, False),
        ("12", False, True),
    ]
    assert mine[0]["jumpUrl"].endswith(f"/{GUILD}/5/10") and mine[0]["entrants"] == 2


def test_me_retirer_withdraws_me_alone_and_refreshes_the_announcement(giveaways):
    http, repo, refreshed = giveaways
    assert http.post(f"{BASE}/giveaways/10/leave").json() == {"withdrawn": True}
    assert repo.items["10"].entrants == ["7"] and refreshed == [10]
    assert http.post(f"{BASE}/giveaways/10/leave").json() == {"withdrawn": False}
    over = http.post(f"{BASE}/giveaways/12/leave")
    assert over.status_code == 409 and refreshed == [10]
    assert http.post(f"{BASE}/giveaways/abc/leave").status_code == 404


def test_my_suggestions_with_their_votes_and_reason(store_config, monkeypatch):
    asked = []

    class Repo:
        def __init__(self, gid):
            pass

        async def list_by_author(self, author_id, limit):
            asked.append((author_id, limit))
            return [
                Suggestion(
                    id=3,
                    guild_id=GUILD,
                    channel_id="5",
                    message_id="77",
                    author_id=ME,
                    text="Un salon musique " * 10,
                    status="denied",
                    reason="Déjà fait",
                    votes={"1": "up", "2": "up", "3": "down"},
                    created_at=NOW,
                )
            ]

    monkeypatch.setattr(member_space, "SuggestionsRepository", Repo)
    [s] = asyncio.run(member_space.suggestions(GUILD, ME))
    assert asked == [(ME, member_space.MY_SUGGESTIONS)]
    assert (s["number"], s["status"], s["up"], s["down"], s["reason"]) == (
        3,
        "denied",
        2,
        1,
        "Déjà fait",
    )
    assert len(s["title"]) <= 80 and s["jumpUrl"].endswith("/5/77")


# ── The gates ──────────────────────────────────────────────────────────


def test_module_off_member_elsewhere_or_extension_not_loaded(store_config):
    on(store_config, "moduleZunivers")
    http = client(member_ctx())
    assert http.get(f"{BASE}/spotify").status_code == 404  # Spotify is off
    assert http.get(f"{BASE}/zunivers").status_code == 503  # on, but not loaded
    assert client(member_ctx(member_of=())).get(f"{BASE}/zunivers").status_code == 403
