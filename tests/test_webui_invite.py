"""``/invite``: Discord's page to add the bot, asking for what the modules use."""

from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from interactions import Permissions
from webui_fakes import FakeWebUI

from src.webui.guild_health import MODULE_PERMISSIONS, REQUIRED_PERMISSIONS
from src.webui.invite import INVITE_PERMISSIONS
from src.webui.routes import frontend


def get_invite(ctx):
    app = FastAPI()
    app.include_router(frontend.create_router(ctx))
    return TestClient(app).get("/invite", follow_redirects=False)


def test_a_visitor_is_sent_to_discord_with_the_permissions():
    resp = get_invite(FakeWebUI(session=None))
    assert resp.status_code == 302
    url = urlsplit(resp.headers["location"])
    assert url.hostname == "discord.com"
    assert parse_qs(url.query) == {
        "client_id": ["42"],
        "scope": ["bot applications.commands"],
        "permissions": [str(INVITE_PERMISSIONS)],
    }


def test_without_an_app_id_there_is_no_link():
    ctx = FakeWebUI(session=None)
    ctx.oauth.client_id = ""
    assert get_invite(ctx).status_code == 404


def test_it_never_asks_to_be_administrator():
    asked = Permissions(INVITE_PERMISSIONS)
    for power in (Permissions.ADMINISTRATOR, Permissions.MANAGE_GUILD, Permissions.MANAGE_WEBHOOKS):
        assert power not in asked


def test_it_covers_what_the_health_card_checks():
    asked = Permissions(INVITE_PERMISSIONS)
    needed = [flag for flag, _ in REQUIRED_PERMISSIONS]
    needed += [flag for needs in MODULE_PERMISSIONS.values() for _, flag, _ in needs]
    assert [flag for flag in needed if flag not in asked] == []
