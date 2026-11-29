"""Sanctions from the dashboard (P46): the commands' own helpers, the permission each
command asks for and the role order, read live on the moderator."""

import pytest
from discord_fakes import FakeBot, FakeChannel, FakeGuild, FakeMember, FakeRole, bare_extension
from fastapi import FastAPI
from fastapi.testclient import TestClient
from interactions import Permissions
from webui_fakes import FakeWebUI, member_session

import src.webui.routes.moderation as routes
from extensions.moderation import ModerationExtension

GUILD = "1"
URL = f"/api/servers/{GUILD}/moderation/sanctions"
MOD = Permissions.MODERATE_MEMBERS


class MemoryCases:
    def __init__(self):
        self.cases = []

    async def next_case_id(self):
        return len(self.cases) + 1

    async def add(self, infraction):
        self.cases.append(infraction)
        return infraction

    async def count_active_warnings(self, user_id):
        return sum(1 for c in self.cases if c.type == "warn" and c.user_id == user_id)


@pytest.fixture
def server(store_config, monkeypatch):
    store_config(
        {
            "servers": {
                GUILD: {
                    "moduleModeration": {
                        "enabled": True,
                        "dmOnAction": True,
                        "modLogChannelId": "20",
                    }
                }
            }
        }
    )
    guild = FakeGuild(1, "Le serveur")
    modlog = guild.add_channel(FakeChannel(20, "modlog"))
    members = {
        "mod": guild.add_member(
            FakeMember(3, "modo", roles=[FakeRole(30, position=10)], permissions=MOD)
        ),
        "kicker": guild.add_member(
            FakeMember(
                4,
                "kicker",
                roles=[FakeRole(31, position=10)],
                permissions=MOD | Permissions.KICK_MEMBERS | Permissions.BAN_MEMBERS,
            )
        ),
        "target": guild.add_member(FakeMember(7, "cible", roles=[FakeRole(32, position=1)])),
        "boss": guild.add_member(FakeMember(8, "chef", roles=[FakeRole(33, position=20)])),
    }
    bot = FakeBot(guild)
    repo = MemoryCases()
    ext = bare_extension(ModerationExtension, bot, repository=lambda gid: repo)
    audits = []

    async def record(guild_id, session, action, **kwargs):
        audits.append((action, kwargs.get("target")))

    monkeypatch.setattr(routes.audit, "record", record)
    return guild, ext, repo, modlog, members, audits


def client(ext, user_id="3", loaded=True):
    ctx = FakeWebUI(bot=ext.bot, session=member_session(user_id, []))
    if loaded:
        ctx.extension_methods[("moduleModeration", "sanction")] = ext.sanction
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def test_a_moderator_warns_as_with_avertir(server):
    _, ext, repo, modlog, members, audits = server
    response = client(ext).post(URL, json={"action": "warn", "user_id": "7", "reason": "Spam"})
    assert response.json() == {"case": 1}
    [case] = repo.cases
    assert (case.type, case.user_id, case.moderator_id, case.reason) == ("warn", "7", "3", "Spam")
    assert "avertissement" in members["target"].dms[0] and "Spam" in members["target"].dms[0]
    assert modlog.sent, "the case is in the modlog, as from the command"
    assert audits == [("moderation.warn", "7")]


def test_a_timeout_reads_its_duration(server):
    _, ext, repo, _, members, _ = server
    http = client(ext)
    bad = http.post(URL, json={"action": "timeout", "user_id": "7", "duration": "bientôt"})
    assert bad.status_code == 422 and repo.cases == []
    assert http.post(URL, json={"action": "timeout", "user_id": "7", "duration": "1h"}).json() == {
        "case": 1
    }
    assert repo.cases[0].duration_seconds == 3600 and members["target"].timeouts


def test_each_sanction_takes_the_commands_permission(server):
    guild, ext, repo, _, _, _ = server
    http = client(ext)  # MODERATE_MEMBERS only
    for action in ("kick", "ban"):
        refused = http.post(URL, json={"action": action, "user_id": "7"})
        assert refused.status_code == 403 and "comme dans Discord" in refused.json()["detail"]
    assert guild.kicks == guild.bans == [] and repo.cases == []


def test_the_role_order_holds(server):
    _, ext, repo, _, _, audits = server
    refused = client(ext).post(URL, json={"action": "warn", "user_id": "8"})
    assert refused.status_code == 403 and "rang égal ou supérieur" in refused.json()["detail"]
    assert repo.cases == [] and audits == []


def test_a_ban_with_its_messages_then_an_unban(server):
    guild, ext, repo, _, members, audits = server
    http = client(ext, user_id="4")
    ban = http.post(
        URL, json={"action": "ban", "user_id": "7", "reason": "Raids", "delete_days": 7}
    )
    assert ban.json() == {"case": 1}
    [(banned, kwargs)] = guild.bans
    assert banned is members["target"] and kwargs["delete_message_seconds"] == 7 * 86400
    assert "banni" in members["target"].dms[0]
    assert http.post(URL, json={"action": "unban", "user_id": "7"}).json() == {"case": 2}
    assert guild.unbans and [c.type for c in repo.cases] == ["ban", "unban"]
    assert audits == [("moderation.ban", "7"), ("moderation.unban", "7")]


def test_a_refused_ban_corrects_the_dm_and_records_nothing(server):
    guild, ext, repo, _, members, _ = server

    async def refuse(user, **kwargs):
        raise RuntimeError("Missing Permissions")

    guild.ban = refuse
    refused = client(ext, user_id="4").post(URL, json={"action": "ban", "user_id": "7"})
    assert refused.status_code == 409 and "Impossible de bannir" in refused.json()["detail"]
    assert repo.cases == [] and "Finalement" in members["target"].dms[-1]


def test_unknown_member_module_off_or_not_loaded(server, store_config):
    _, ext, repo, _, _, _ = server
    assert client(ext).post(URL, json={"action": "warn", "user_id": "55"}).status_code == 404
    assert (
        client(ext, loaded=False).post(URL, json={"action": "warn", "user_id": "7"}).status_code
        == 503
    )
    store_config({"servers": {GUILD: {"moduleModeration": {"enabled": False}}}})
    assert client(ext).post(URL, json={"action": "warn", "user_id": "7"}).status_code == 409
    assert repo.cases == []


def test_another_servers_admin_sanctions_nobody(server):
    _, ext, repo, _, _, _ = server
    ctx = FakeWebUI(bot=ext.bot, session=member_session("3", []), manages=set())
    ctx.extension_methods[("moduleModeration", "sanction")] = ext.sanction
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    assert TestClient(app).post(URL, json={"action": "warn", "user_id": "7"}).status_code == 403
    assert repo.cases == []
