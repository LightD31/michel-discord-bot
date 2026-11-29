"""No id is typed by hand (P43): role menus, feeds, recurring expenses, bans and cases autocomplete."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from discord_fakes import FakeChannel, FakeCtx, FakeGuild, FakeMember, bare_extension, run

import extensions.tricount.recurring as recurring_module
from extensions.moderation import ModerationExtension
from extensions.reactionroles import ReactionRolesExtension
from extensions.rss import RssExtension
from extensions.tricount import TricountExtension
from features.moderation import Infraction
from features.reactionroles import RoleMenu, RoleMenuEntry
from src.core import clock

GUILD = 1


def typing(ctx, text=""):
    ctx.input_text = text
    return ctx


@pytest.fixture
def place():
    guild = FakeGuild(GUILD)
    channel = guild.add_channel(FakeChannel(10, "roles"))
    admin = guild.add_member(FakeMember(3, "alice"))
    guild.add_member(FakeMember(7, "bob"))
    return guild, channel, FakeCtx(admin, channel)


def menu(menu_id, title):
    return RoleMenu(
        _id=menu_id,
        guild_id=str(GUILD),
        channel_id="10",
        title=title,
        entries=[RoleMenuEntry(role_id="20", label="Rôle")],
        created_by="3",
        created_at=clock.now(),
    )


async def test_role_menus_by_title_and_channel(place, store_config):
    store_config({"servers": {str(GUILD): {"moduleReactionRoles": {"enabled": True}}}})
    _, _, ctx = place

    class Menus:
        async def list(self):
            return [menu("a1", "Couleurs"), menu("b2", "Jeux")]

    ext = bare_extension(ReactionRolesExtension, ctx.bot, repository=lambda gid: Menus())
    await run(ReactionRolesExtension.menu_choices, ext, typing(ctx, "coul"))
    assert ctx.replies[-1]["choices"] == [{"name": "Couleurs · #roles", "value": "a1"}]
    await run(ReactionRolesExtension.menu_choices, ext, typing(ctx, "b2"))  # a pasted id
    assert [c["value"] for c in ctx.replies[-1]["choices"]] == ["b2"]


async def test_no_role_menus_where_the_module_is_off(place, store_config):
    store_config({"servers": {str(GUILD): {}}})
    _, _, ctx = place
    ext = bare_extension(ReactionRolesExtension, ctx.bot, repository=lambda gid: None)
    await run(ReactionRolesExtension.menu_choices, ext, typing(ctx))
    assert ctx.replies[-1]["choices"] == []


async def test_feeds_by_their_name(place, store_config):
    feeds = {"f1": {"url": "https://a.example/rss", "label": "Actus"}, "f2": "https://b.example"}
    store_config({"servers": {str(GUILD): {"moduleRss": {"enabled": True, "rssFeeds": feeds}}}})
    _, _, ctx = place
    ext = bare_extension(RssExtension, ctx.bot)
    await run(RssExtension.feed_choices, ext, typing(ctx))
    assert ctx.replies[-1]["choices"] == [
        {"name": "Actus", "value": "f1"},
        {"name": "f2", "value": "f2"},
    ]


async def test_my_recurring_expenses(place, monkeypatch):
    _, _, ctx = place
    asked = []

    class Repo:
        def __init__(self, guild_id):
            pass

        async def list_active_recurring(self, user_id, group_name=None):
            asked.append(user_id)
            return [
                {"_id": "r1", "description": "Loyer", "amount": 450.0, "group_name": "Coloc"},
                {"_id": "r2", "description": "Netflix", "amount": 13.49, "group_name": "Coloc"},
            ]

    monkeypatch.setattr(recurring_module, "TricountRepository", Repo)
    ext = bare_extension(TricountExtension, ctx.bot)
    await run(TricountExtension._arreter_recurrence_ac, ext, typing(ctx, "net"))
    assert asked == [3], "only the member's own recurring expenses"
    assert ctx.replies[-1]["choices"] == [
        {"name": "Netflix — 13.49€ · Coloc", "value": "r2"},
    ]


async def test_bans_by_name(place, store_config):
    store_config({"servers": {str(GUILD): {"moduleModeration": {"enabled": True}}}})
    guild, _, ctx = place
    banned = SimpleNamespace(username="troll", id=99)

    async def fetch_bans():
        return [SimpleNamespace(user=banned)]

    guild.fetch_bans = fetch_bans
    ext = bare_extension(ModerationExtension, ctx.bot)
    await run(ModerationExtension.banned_choices, ext, typing(ctx, "tro"))
    assert ctx.replies[-1]["choices"] == [{"name": "troll (99)", "value": "99"}]


async def test_bans_unreadable_offer_nothing(place, store_config):
    store_config({"servers": {str(GUILD): {"moduleModeration": {"enabled": True}}}})
    guild, _, ctx = place

    async def fetch_bans():
        raise RuntimeError("403")

    guild.fetch_bans = fetch_bans
    ext = bare_extension(ModerationExtension, ctx.bot)
    await run(ModerationExtension.banned_choices, ext, typing(ctx))
    assert ctx.replies[-1]["choices"] == []


def case(number, *, active=True, user="7"):
    return Infraction(
        id=number,
        guild_id=str(GUILD),
        user_id=user,
        moderator_id="3",
        type="warn",
        active=active,
        created_at=clock.now() - timedelta(days=number),
    )


async def test_cases_by_number_and_member_and_retirer_only_offers_active_ones(place, store_config):
    store_config({"servers": {str(GUILD): {"moduleModeration": {"enabled": True}}}})
    _, _, ctx = place
    asked = []

    class Cases:
        async def list(self, *, active=None, limit=None, **_):
            asked.append(active)
            cases = [case(2), case(1, active=False)]
            return [c for c in cases if active is None or c.active == active]

    ext = bare_extension(ModerationExtension, ctx.bot, repository=lambda gid: Cases())
    await run(ModerationExtension.case_choices, ext, typing(ctx))
    names = [c["name"] for c in ctx.replies[-1]["choices"]]
    assert [c["value"] for c in ctx.replies[-1]["choices"]] == [2, 1], "numbers, not strings"
    assert names[0].startswith("#2 · ⚠️ Avertissement · bob · ")
    await run(ModerationExtension.active_case_choices, ext, typing(ctx))
    assert [c["value"] for c in ctx.replies[-1]["choices"]] == [2]
    assert asked == [None, True]
    await run(ModerationExtension.case_choices, ext, typing(ctx, "bob"))
    assert len(ctx.replies[-1]["choices"]) == 2
