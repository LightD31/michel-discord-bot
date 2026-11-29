"""Module pages that show their module (P44): birthdays, the AI ranking, polls, the Zevent recap."""

from datetime import date, datetime, timedelta

import pytest
from discord_fakes import FakeBot, FakeGuild, FakeMember
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webui_fakes import FakeWebUI

import src.webui.routes.module_pages as routes
from features.ai.models import Comparison, ComparisonAnswer
from features.birthday import BirthdayEntry
from features.polls.models import Poll
from src.core import clock
from src.webui.errors import install_error_handlers

GUILD = "1"
BASE = f"/api/servers/{GUILD}"


@pytest.fixture
def bot():
    guild = FakeGuild(1)
    for uid, name in ((3, "alice"), (4, "bob"), (5, "carl")):
        guild.add_member(FakeMember(uid, name))
    return FakeBot(guild)


def client(bot, ctx=None) -> TestClient:
    ctx = ctx or FakeWebUI(bot=bot)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def test_the_next_birthdays_with_an_age_only_where_given(bot, monkeypatch):
    today = date(2026, 11, 29)
    monkeypatch.setattr(
        routes.clock, "local_now", lambda: datetime(2026, 11, 29, 12, tzinfo=clock.LOCAL_TZ)
    )

    class Birthdays:
        def __init__(self, guild_id):
            pass

        async def find_all(self):
            return [
                BirthdayEntry(user=3, date=datetime(1990, 12, 1), timezone="Europe/Paris"),
                BirthdayEntry(
                    user=4, date=datetime(1995, 11, 29), timezone="Europe/Paris", hideyear=True
                ),
                BirthdayEntry(user=5, date=datetime(1904, 1, 2), timezone="Europe/Paris"),
            ]

    monkeypatch.setattr(routes, "BirthdayRepository", Birthdays)
    data = client(bot).get(f"{BASE}/birthdays").json()
    assert data["total"] == 3
    assert [(b["name"], b["in_days"], b["age"]) for b in data["birthdays"]] == [
        ("bob", 0, None),  # the year hidden: no age
        ("alice", 2, 36),
        ("carl", (date(2027, 1, 2) - today).days, None),  # no year given
    ]
    assert data["birthdays"][0]["label"] == "dimanche 29 novembre 2026"


def answer(key):
    return ComparisonAnswer(key=key, api="x", model_id=key, display_name=key.upper(), content="")


def test_the_ai_ranking_and_the_limits_but_no_bot_wide_count(bot, monkeypatch, store_config):
    store_config({"config": {"AI": {"dailyCallLimit": 300, "userDailyCallLimit": 20}}})

    class Comparisons:
        def __init__(self, guild_id):
            pass

        async def list_for_stats(self):
            closes = clock.now() + timedelta(hours=1)
            return [
                Comparison("q", "3", "10", [answer("a"), answer("b")], closes, votes={"4": "a"}),
                Comparison("q", "3", "10", [answer("a"), answer("b")], closes, votes={"5": "a"}),
            ]

    monkeypatch.setattr(routes, "AiComparisonRepository", Comparisons)
    data = client(bot).get(f"{BASE}/ai/ranking").json()
    assert data["voted"] == 2
    assert [(m["name"], m["wins"], m["appearances"]) for m in data["models"]] == [
        ("A", 2, 2),
        ("B", 0, 2),
    ]
    assert data["limits"] == {"paused": False, "daily": 300, "per_member": 20}


def test_running_polls_count_voters_never_who(bot, monkeypatch):
    class Polls:
        def __init__(self, guild_id):
            pass

        async def list_open(self):
            return [
                Poll(
                    channel_id="10",
                    message_id="500",
                    author_id="3",
                    question="Pizza ?",
                    options=["oui", "non"],
                    mode="ranked",
                    votes={"4": [0, 1], "5": [1, 0]},
                )
            ]

    monkeypatch.setattr(routes, "PollRepository", Polls)
    [poll] = client(bot).get(f"{BASE}/polls").json()["polls"]
    assert (poll["question"], poll["author"], poll["voters"], poll["mode"]) == (
        "Pizza ?",
        "alice",
        2,
        "Classement",
    )
    assert "votes" not in poll and poll["closes_at"] is None
    assert poll["url"].endswith(f"/{GUILD}/10/500")


@pytest.fixture
def zevent_on(store_config):
    store_config({"servers": {GUILD: {"moduleZevent": {"enabled": True}}}})


def test_the_zevent_recap_goes_through_the_tracker(bot, zevent_on, monkeypatch):
    asked, audits = [], []

    async def publish(guild_id):
        asked.append(guild_id)

    async def record(guild_id, session, action, **kwargs):
        audits.append(action)

    monkeypatch.setattr(routes.audit, "record", record)
    ctx = FakeWebUI(bot=bot)
    ctx.extension_methods[("moduleZevent", "publish_final_recap")] = publish
    assert client(bot, ctx).post(f"{BASE}/zevent/final-recap").json() == {"published": True}
    assert asked == [GUILD] and audits == ["zevent.final_recap"]


def test_the_trackers_refusal_is_said(bot, zevent_on):
    async def publish(guild_id):
        return "Le message de suivi est introuvable : choisis son salon dans les réglages."

    ctx = FakeWebUI(bot=bot)
    ctx.extension_methods[("moduleZevent", "publish_final_recap")] = publish
    response = client(bot, ctx).post(f"{BASE}/zevent/final-recap")
    assert response.status_code == 409 and "introuvable" in response.json()["detail"]


def test_no_recap_without_the_module_or_the_tracker(bot, store_config, zevent_on):
    assert client(bot).post(f"{BASE}/zevent/final-recap").status_code == 503  # not loaded
    store_config({"servers": {GUILD: {"moduleZevent": {"enabled": False}}}})
    assert client(bot).post(f"{BASE}/zevent/final-recap").status_code == 409


@pytest.mark.parametrize("path", ["birthdays", "ai/ranking", "polls", "rss/feeds"])
def test_another_servers_admin_reads_nothing(bot, path):
    assert client(bot, FakeWebUI(bot=bot, manages=set())).get(f"{BASE}/{path}").status_code == 403


# ── RSS feeds (P44) ──────────────────────────────────────────────────


@pytest.fixture
def feeds(monkeypatch, store_config):
    from features.rss import RssFeedState

    store_config(
        {
            "servers": {
                GUILD: {
                    "moduleRss": {
                        "enabled": True,
                        "rssFeeds": {"f1": {"url": "https://a.test/rss", "label": "Actus"}},
                    }
                }
            }
        }
    )
    stored = {
        "f1": RssFeedState(_id="f1", last_poll_at=clock.now(), last_error="HTTP 503", failures=2)
    }

    class Feeds:
        def __init__(self, guild_id):
            pass

        async def states(self):
            return dict(stored)

        async def delete(self, feed_id):
            return 1 if stored.pop(feed_id, None) else 0

    monkeypatch.setattr(routes, "RssRepository", Feeds)
    audits = []

    async def record(guild_id, session, action, **kwargs):
        audits.append((action, kwargs.get("target")))

    monkeypatch.setattr(routes.audit, "record", record)
    return stored, audits


def test_each_feed_says_how_it_is_doing(bot, feeds):
    [feed] = client(bot).get(f"{BASE}/rss/feeds").json()["feeds"]
    assert (feed["id"], feed["label"], feed["failures"]) == ("f1", "Actus", 2)
    assert feed["last_error"] == "HTTP 503" and feed["retry_at"] and feed["has_state"]


def test_a_feed_is_reset_once(bot, feeds):
    stored, audits = feeds
    http = client(bot)
    assert http.post(f"{BASE}/rss/f1/reset").json() == {"reset": "f1"}
    assert stored == {} and audits == [("rss.reset", "f1")]
    again = http.post(f"{BASE}/rss/f1/reset")
    assert again.status_code == 409 and "rien à réinitialiser" in again.json()["detail"]
    assert http.post(f"{BASE}/rss/nope/reset").status_code == 404
