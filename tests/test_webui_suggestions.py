"""The suggestions board on its module page: the staff decide from the dashboard (P44)."""

import pytest
from discord_fakes import FakeBot, FakeChannel, FakeGuild, FakeMember, FakeMessage, FakeRole
from fastapi import FastAPI
from fastapi.testclient import TestClient
from interactions import Embed, Permissions
from suggestion_fakes import MemorySuggestions
from webui_fakes import FakeWebUI, member_session

import src.discord_ext.suggestions as shared
import src.webui.routes.suggestions as routes
from features.suggestions import Suggestion
from src.core import clock
from src.webui.errors import install_error_handlers

GUILD = "1"
BASE = f"/api/servers/{GUILD}/suggestions"
STAFF = 600


@pytest.fixture
def board(monkeypatch, store_config):
    store_config(
        {"servers": {GUILD: {"moduleSuggestions": {"enabled": True, "staffRoleId": str(STAFF)}}}}
    )
    guild = FakeGuild(1, "Le serveur")
    channel = guild.add_channel(FakeChannel(10, "idees"))
    guild.add_member(FakeMember(3, "alice", roles=[FakeRole(STAFF, "Staff")]))
    guild.add_member(FakeMember(4, "carl"))  # an admin of the dashboard, not staff
    author = guild.add_member(FakeMember(7, "bob"))
    message = FakeMessage(500, embeds=[Embed(title="Suggestion #1")], channel=channel)
    channel.messages[500] = message
    repo = MemorySuggestions()
    repo.items[1] = Suggestion(
        id=1,
        guild_id=GUILD,
        channel_id="10",
        message_id="500",
        author_id="7",
        title="Un salon musique",
        text="Pour partager nos playlists.",
        votes={"3": "up", "4": "up", "8": "down"},
        created_at=clock.now(),
    )
    monkeypatch.setattr(routes, "SuggestionsRepository", lambda guild_id: repo)

    async def edit(message, **kwargs):
        await message.edit(**kwargs)

    monkeypatch.setattr(shared, "edit_message_if_changed", edit)
    audits = []

    async def record(guild_id, session, action, **kwargs):
        audits.append((action, kwargs.get("target"), kwargs.get("details")))

    monkeypatch.setattr(routes.audit, "record", record)
    return repo, message, author, audits, FakeBot(guild)


def client(bot, user_id="3"):
    ctx = FakeWebUI(bot=bot, session=member_session(user_id, []))
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def test_the_board_lists_counts_and_who_may_decide(board):
    *_, bot = board
    data = client(bot).get(f"{BASE}?status=pending").json()
    assert data["enabled"] is True and data["can_decide"] is True
    [item] = data["suggestions"]
    assert (item["id"], item["title"], item["author"]) == (1, "Un salon musique", "bob")
    assert (item["up"], item["down"]) == (2, 1)
    assert item["next"] == ["approved", "denied", "implemented"]
    assert "votes" not in item, "counts, never who voted"
    assert client(bot, "4").get(BASE).json()["can_decide"] is False


def test_an_anonymous_server_keeps_its_authors_hidden(board, store_config):
    *_, bot = board
    settings = {"enabled": True, "staffRoleId": str(STAFF), "anonymous": True}
    store_config({"servers": {GUILD: {"moduleSuggestions": settings}}})
    [item] = client(bot).get(BASE).json()["suggestions"]
    assert item["author"] == "Anonyme"


def test_the_staff_decide_as_with_the_cards_buttons(board):
    repo, message, author, audits, bot = board
    response = client(bot).post(
        f"{BASE}/1/decide", json={"status": "approved", "reason": "  Bonne idée  "}
    )
    assert response.status_code == 200, response.text
    stored = repo.items[1]
    assert (stored.status, stored.reason, stored.decided_by) == ("approved", "Bonne idée", "3")
    assert message.edits, "the card shows the decision"
    assert author.dms and "approuvée" in author.dms[0] and "Bonne idée" in author.dms[0]
    assert audits == [("suggestion.decide", "#1", {"status": "approved"})]
    # Approved, it can still be implemented, not approved again.
    again = client(bot).post(f"{BASE}/1/decide", json={"status": "approved"})
    assert again.status_code == 409 and "déjà" in again.json()["detail"]
    assert client(bot).post(f"{BASE}/1/decide", json={"status": "implemented"}).status_code == 200


def test_an_admin_who_isnt_staff_decides_nothing(board):
    repo, message, _, audits, bot = board
    response = client(bot, "4").post(f"{BASE}/1/decide", json={"status": "denied"})
    assert response.status_code == 403
    assert repo.items[1].status == "pending" and not message.edits and audits == []


def test_an_administrator_is_staff(board):
    repo, *_, bot = board
    bot.get_guild(1).add_member(FakeMember(5, "dana", permissions=Permissions.ADMINISTRATOR))
    assert client(bot, "5").post(f"{BASE}/1/decide", json={"status": "denied"}).status_code == 200
    assert repo.items[1].status == "denied"


def test_with_the_module_off_nothing_is_decided(board, store_config):
    repo, *_, bot = board
    store_config({"servers": {GUILD: {"moduleSuggestions": {"enabled": False}}}})
    assert client(bot).post(f"{BASE}/1/decide", json={"status": "denied"}).status_code == 409
    assert repo.items[1].status == "pending"


def test_unknown_suggestion_status_or_decision(board):
    *_, bot = board
    http = client(bot)
    assert http.post(f"{BASE}/9/decide", json={"status": "denied"}).status_code == 404
    assert http.post(f"{BASE}/1/decide", json={"status": "pending"}).status_code == 422
    assert http.get(f"{BASE}?status=nope").status_code == 422
