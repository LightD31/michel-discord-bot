"""LLDAP on the dashboard (P45): the accounts and the sync for administrators, and a
member's own account in « Mon espace »."""

from types import SimpleNamespace

import pytest
from discord_fakes import FakeBot, FakeGuild, FakeMember
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webui_fakes import FakeWebUI, member_session

import src.webui.routes.lldap as routes
from features.lldap import SyncReport
from src.core.permissions import ADMINISTRATOR, MANAGE_GUILD
from src.integrations.lldap import LldapError

GUILD = "1"
ADMIN_BASE = f"/api/servers/{GUILD}/lldap"
ME_BASE = f"/api/me/servers/{GUILD}/lldap"


@pytest.fixture
def lldap(monkeypatch, store_config):
    store_config({"servers": {GUILD: {"moduleLldap": {"enabled": True}}}})
    guild = FakeGuild(1)
    guild.add_member(FakeMember(3, "alice"))
    guild.add_member(FakeMember(7, "bob"))
    calls = {"synced": [], "registered": []}
    accounts = [
        {"user_id": "alice", "discord_id": "3", "groups": ["membres"]},
        {"user_id": "stranger", "discord_id": "98", "groups": ["membres"]},  # not on this server
    ]

    async def linked_accounts(guild_id):
        return accounts

    async def run_sync(guild_ids):
        calls["synced"].append(guild_ids)
        return SyncReport(added=2)

    async def register_member(guild_id, member, email, username):
        calls["registered"].append((guild_id, member.id, email, username))
        if email == "pris@exemple.fr":
            return SimpleNamespace(problem="Cette adresse e-mail est déjà utilisée.")
        return SimpleNamespace(
            problem=None,
            user_id=username or member.username,
            password="Temp-1234",  # pragma: allowlist secret
            login="https://ldap.example/login",
            service="Le cloud",
        )

    audits = []

    async def record(guild_id, session, action, **kwargs):
        audits.append(action)

    monkeypatch.setattr(routes.audit, "record", record)
    methods = {
        ("moduleLldap", "linked_accounts"): linked_accounts,
        ("moduleLldap", "run_sync"): run_sync,
        ("moduleLldap", "register_member"): register_member,
    }
    return FakeBot(guild), methods, calls, audits


def client(bot, methods, user_id="3", permissions=ADMINISTRATOR, member_of=(GUILD,)):
    ctx = FakeWebUI(
        bot=bot,
        session=member_session(user_id, []),
        permissions=permissions,
        member_of=member_of,
    )
    ctx.extension_methods.update(methods)
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def test_an_administrator_sees_this_servers_accounts_only(lldap):
    bot, methods, *_ = lldap
    data = client(bot, methods).get(f"{ADMIN_BASE}/accounts").json()
    assert data == {"accounts": [{"user_id": "alice", "member": "alice", "groups": ["membres"]}]}


def test_the_sync_runs_for_this_server_and_reports(lldap):
    bot, methods, calls, audits = lldap
    data = client(bot, methods).post(f"{ADMIN_BASE}/sync").json()
    assert calls["synced"] == [[GUILD]] and "2 ajout(s)" in data["report"]
    assert audits == ["lldap.sync"]


def test_manage_guild_is_not_enough(lldap):
    bot, methods, calls, _ = lldap
    http = client(bot, methods, permissions=MANAGE_GUILD)
    assert http.get(f"{ADMIN_BASE}/accounts").status_code == 403
    assert http.post(f"{ADMIN_BASE}/sync").status_code == 403
    assert calls["synced"] == []


def test_an_unreachable_server_says_so(lldap):
    bot, methods, *_ = lldap

    async def broken(guild_id):
        raise LldapError("connection refused")

    methods[("moduleLldap", "linked_accounts")] = broken
    response = client(bot, methods).get(f"{ADMIN_BASE}/accounts")
    assert response.status_code == 502 and "ne répond pas" in response.json()["detail"]


def test_without_the_extension_or_the_module(lldap, store_config):
    bot, methods, *_ = lldap
    assert client(bot, {}).get(f"{ADMIN_BASE}/accounts").status_code == 503
    store_config({"servers": {GUILD: {"moduleLldap": {"enabled": False}}}})
    assert client(bot, methods).post(f"{ADMIN_BASE}/sync").status_code == 409
    assert client(bot, methods).get(ME_BASE).status_code == 404


def test_a_member_reads_their_own_account(lldap):
    bot, methods, *_ = lldap
    assert client(bot, methods, user_id="3", permissions=0).get(ME_BASE).json() == {
        "account": {"user_id": "alice", "groups": ["membres"]}
    }
    assert client(bot, methods, user_id="7", permissions=0).get(ME_BASE).json() == {"account": None}


def test_a_member_creates_their_account_once_and_sees_the_password_once(lldap):
    bot, methods, calls, _ = lldap
    http = client(bot, methods, user_id="7", permissions=0)
    created = http.post(ME_BASE, json={"email": "bob@exemple.fr", "username": "bobby"}).json()
    assert created == {
        "user_id": "bobby",
        "password": "Temp-1234",  # pragma: allowlist secret
        "login": "https://ldap.example/login",
        "service": "Le cloud",
    }
    assert calls["registered"] == [(GUILD, 7, "bob@exemple.fr", "bobby")]
    refused = http.post(ME_BASE, json={"email": "pris@exemple.fr"})
    assert refused.status_code == 409 and "déjà utilisée" in refused.json()["detail"]


def test_not_a_member_creates_nothing(lldap):
    bot, methods, calls, _ = lldap
    http = client(bot, methods, user_id="7", permissions=0, member_of=())
    assert http.post(ME_BASE, json={"email": "bob@exemple.fr"}).status_code == 403
    assert calls["registered"] == []
