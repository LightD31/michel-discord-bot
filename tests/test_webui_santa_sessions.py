"""The Secret Santa session from its card (P45): created by an administrator, changed or
cancelled by its creator or an administrator, as in Discord."""

from datetime import datetime

import pytest
from discord_fakes import FakeBot, FakeChannel, FakeGuild, FakeMember, FakeMessage
from fastapi import FastAPI
from fastapi.testclient import TestClient
from interactions import Embed, Permissions
from santa_fakes import MemorySanta
from webui_fakes import FakeWebUI, member_session

import src.discord_ext.secretsanta as draw_module
import src.webui.routes.secretsanta as routes
from features.secretsanta import SecretSantaSession
from src.core import clock
from src.core.permissions import ADMINISTRATOR

GUILD = "1"
BASE = f"/api/servers/{GUILD}/secretsanta/session"


@pytest.fixture
def santa(monkeypatch, store_config):
    store_config({"servers": {GUILD: {"moduleSecretSanta": {"enabled": True}}}})
    monkeypatch.setattr(
        clock, "local_now", lambda: datetime(2026, 11, 29, 12, tzinfo=clock.LOCAL_TZ)
    )
    guild = FakeGuild(1)
    channel = guild.add_channel(FakeChannel(10, "noel"))
    guild.add_member(FakeMember(3, "orga"))
    everything = Permissions.ADMINISTRATOR | Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES
    guild.add_member(FakeMember(5, "admin", permissions=everything))
    repo = MemorySanta()
    monkeypatch.setattr(routes, "SecretSantaRepository", lambda: repo)

    async def edit(message, **kwargs):
        await message.edit(**kwargs)

    monkeypatch.setattr(draw_module, "edit_message_if_changed", edit)
    audits = []

    async def record(guild_id, session, action, **kwargs):
        audits.append(action)

    monkeypatch.setattr(routes.audit, "record", record)
    return repo, channel, audits, FakeBot(guild)


def client(bot, user_id="5", permissions=ADMINISTRATOR):
    ctx = FakeWebUI(bot=bot, session=member_session(user_id, []), permissions=permissions)
    forgotten = []
    ctx.extension_methods[("moduleSecretSanta", "forget_relay")] = forgotten.append
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    return TestClient(app), forgotten


def test_an_administrator_creates_the_session_from_the_card(santa):
    repo, channel, audits, bot = santa
    http, forgotten = client(bot)
    body = {"channel_id": "10", "budget": " 20 € ", "exchange": "24/12", "shipping": True}
    assert http.post(BASE, json=body).json() == {"created": True}
    s = repo.session
    assert (s.created_by, s.channel_id, s.budget, s.exchange_date, s.shipping) == (
        5,
        10,
        "20 €",
        "2026-12-24",
        True,
    )
    announcement = channel.messages[s.message_id]
    assert "jeudi 24 décembre 2026" in announcement.embeds[0].description
    assert forgotten == ["guild_1"] and audits == ["secretsanta.create"]


def test_creating_is_for_administrators_only(santa):
    repo, _, audits, bot = santa
    http, _ = client(bot, user_id="3", permissions=0)
    refused = http.post(BASE, json={"channel_id": "10"})
    assert refused.status_code == 403 and "administrateurs" in refused.json()["detail"]
    assert repo.session is None and audits == []


def test_one_session_at_a_time_and_a_readable_date(santa):
    repo, _, _, bot = santa
    http, _ = client(bot)
    unreadable = http.post(BASE, json={"channel_id": "10", "exchange": "à Noël"})
    assert unreadable.status_code == 422 and repo.session is None
    assert http.post(BASE, json={"channel_id": "10"}).status_code == 200
    busy = http.post(BASE, json={"channel_id": "10"})
    assert busy.status_code == 409 and "déjà en cours" in busy.json()["detail"]
    repo.session.is_drawn = True  # a drawn session may be replaced
    assert http.post(BASE, json={"channel_id": "10"}).status_code == 200


def test_the_administrator_must_be_able_to_write_there(santa):
    repo, channel, _, bot = santa
    http, _ = client(bot)
    channel.overrides[5] = Permissions.VIEW_CHANNEL
    refused = http.post(BASE, json={"channel_id": "10"})
    assert refused.status_code == 403 and "#noel" in refused.json()["detail"]
    unknown = http.post(BASE, json={"channel_id": "99"})
    assert unknown.status_code == 422 and repo.session is None


def session(**fields):
    return SecretSantaSession(
        context_id="guild_1", channel_id=10, message_id=77, created_by=3, participants=[3], **fields
    )


def test_the_creator_changes_and_cancels_it(santa):
    repo, channel, audits, bot = santa
    channel.messages[77] = FakeMessage(77, embeds=[Embed(title="🎅")], channel=channel)
    repo.session = session(budget="10 €")
    http, forgotten = client(bot, user_id="3", permissions=0)
    assert http.put(BASE, json={"budget": "30 €", "exchange": "31/12"}).json() == {
        "changed": ["budget", "exchange_date"]
    }
    assert (repo.session.budget, repo.session.exchange_date) == ("30 €", "2026-12-31")
    assert channel.messages[77].edits, "the announcement shows the new details"
    assert http.put(BASE, json={}).status_code == 422
    assert http.delete(BASE).json() == {"cancelled": True}
    assert repo.session is None and forgotten == ["guild_1"]
    assert channel.messages[77].edits[-1]["components"] == []
    assert audits == ["secretsanta.change", "secretsanta.cancel"]


def test_someone_else_neither_changes_nor_cancels(santa):
    repo, _, audits, bot = santa
    repo.session = session()
    http, _ = client(bot, user_id="4", permissions=0)
    assert http.put(BASE, json={"budget": "1 €"}).status_code == 403
    assert http.delete(BASE).status_code == 403
    assert repo.session is not None and audits == []
