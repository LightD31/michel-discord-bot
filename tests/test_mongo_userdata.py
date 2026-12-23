"""/mes-donnees against a real MongoDB: what is deleted, anonymised and kept."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from features.userdata import (
    NOBODY,
    DeparturesRepository,
    UserDataRepository,
    export_json,
    register_forget_hook,
    unregister_forget_hook,
    user_id_of,
)
from features.userdata.stores import STORES
from features.userdata.summary import summary
from src.core import db

pytestmark = pytest.mark.mongo

ME = "111111111111111111"
OTHER = "222222222222222222"


async def seed(mongo):
    g = mongo.guild_collection
    await g("xp").insert_many([{"_id": ME, "xp": 10}, {"_id": OTHER, "xp": 5}])
    await g("xp_events").insert_many([{"user_id": ME}, {"user_id": ME}, {"user_id": OTHER}])
    await g("xp_monthly").insert_one({"_id": {"month": "2025-01", "user_id": ME}, "xp": 3})
    await g("birthday").insert_one({"user": int(ME), "date": "x"})
    await g("task_reminders").insert_one({"user_id": ME, "message": "m"})
    await g("feur_stats").insert_many([{"_id": f"user_{ME}", "total": 2}, {"_id": "guild_total"}])
    await g("feur_events").insert_many([{"user_id": ME}, {"user_id": OTHER}])
    await g("users").insert_one({"_id": ME, "username": "me"})
    await g("achievements").insert_many(
        [
            {"_id": f"{ME}:star", "user_id": ME, "badge": "star"},
            {"_id": f"{OTHER}:star", "user_id": OTHER, "badge": "star"},
        ]
    )
    await g("polls").insert_one({"_id": "p", "author_id": ME, "votes": {ME: [1], OTHER: [0]}})
    await g("suggestions").insert_one({"_id": "s", "author_id": OTHER, "votes": {ME: "up"}})
    await g("playlistItemsFull").insert_one({"_id": "t", "added_by": ME})
    await g("ai_comparisons").insert_one({"_id": "c", "asker_id": ME, "votes": {ME: "gpt"}})
    await g("giveaways").insert_one({"_id": "gw", "winners": [OTHER, ME]})
    await g("confrerie_drafts").insert_one({"_id": "d", "submitter_id": int(ME)})
    await g("infractions").insert_one({"id": 1, "user_id": ME, "type": "warn"})
    await g("secret_santa_sessions").insert_many(
        [
            {"_id": "open", "participants": [int(ME), int(OTHER)], "is_drawn": False},
            {"_id": "drawn", "participants": [int(ME), int(OTHER)], "is_drawn": True},
        ]
    )
    await g("secret_santa_draw_results").insert_one(
        {"_id": "drawn", "results": [[int(ME), int(OTHER)], [int(OTHER), int(ME)]]}
    )
    await g("secret_santa_banned_pairs").insert_one({"_id": "open", "pairs": [[int(ME), 3]]})
    await g("secret_santa_participants").insert_many(
        [
            {"_id": f"drawn:{ME}", "context_id": "drawn", "user_id": int(ME), "wishlist": "thé"},
            {
                "_id": f"drawn:{OTHER}",
                "context_id": "drawn",
                "user_id": int(OTHER),
                "wishlist": "x",
            },
        ]
    )
    await db.mongo_manager.get_global_collection("secret_santa_participants").insert_one(
        {"_id": f"channel_9:{ME}", "context_id": "channel_9", "user_id": int(ME), "wishlist": "dm"}
    )
    await db.mongo_manager.get_global_collection("ai_usage").insert_many(
        [{"_id": f"2026-11-17:user:{ME}", "calls": 3}, {"_id": "2026-11-17:all", "calls": 9}]
    )


async def test_the_export_holds_the_member_and_nobody_else(mongo):
    await seed(mongo)
    data = await UserDataRepository(ME).export([mongo.guild_id])
    mine = data["guilds"][mongo.guild_id]
    assert [d["_id"] for d in mine["xp"]] == [ME]
    assert len(mine["xp_events"]) == 2
    assert [d["badge"] for d in mine["achievements"]] == ["star"]  # theirs only
    polls = mine["polls"]
    assert [p.get("votes") for p in polls] == [None, {ME: [1]}]  # never the others' votes
    assert mine["infractions"][0]["type"] == "warn"
    (draw,) = mine["secret_santa_draw_results"]
    assert all(int(ME) in pair for pair in draw["results"])
    assert data["global"]["ai_usage"][0]["calls"] == 3
    # Their own wish list, never another participant's.
    assert [d["wishlist"] for d in mine["secret_santa_participants"]] == ["thé"]
    assert [d["wishlist"] for d in data["global"]["secret_santa_participants"]] == ["dm"]
    exported = json.loads(export_json(data))
    assert exported["user_id"] == ME


async def test_forgetting_deletes_anonymises_and_keeps(mongo):
    await seed(mongo)
    report = await UserDataRepository(ME).forget([mongo.guild_id])
    g = mongo.guild_collection

    assert await g("xp").find_one({"_id": ME}) is None
    assert await g("xp").find_one({"_id": OTHER}) is not None
    assert await g("xp_events").count_documents({}) == 1
    for name in ("xp_monthly", "birthday", "task_reminders", "users"):
        assert await g(name).count_documents({}) == 0, name
    assert await g("feur_stats").count_documents({}) == 1  # the guild total stays
    assert await g("feur_events").count_documents({"user_id": ME}) == 0
    assert await g("feur_events").count_documents({}) == 1
    assert [d["user_id"] async for d in g("achievements").find()] == [OTHER]

    poll = await g("polls").find_one({"_id": "p"})
    assert poll["author_id"] == NOBODY and ME not in poll["votes"] and OTHER in poll["votes"]
    assert len(poll["votes"]) == 2  # their vote still counts, under a key naming nobody
    assert all(k.startswith("0") for k in poll["votes"] if k != OTHER)
    assert ME not in (await g("suggestions").find_one())["votes"]
    assert (await g("playlistItemsFull").find_one())["added_by"] == NOBODY
    assert (await g("ai_comparisons").find_one())["asker_id"] == NOBODY
    assert (await g("giveaways").find_one())["winners"] == [OTHER, NOBODY]
    assert (await g("confrerie_drafts").find_one())["submitter_id"] == 0

    assert await g("infractions").count_documents({"user_id": ME}) == 1
    sessions = {s["_id"]: s for s in await g("secret_santa_sessions").find().to_list()}
    assert sessions["open"]["participants"] == [int(OTHER)]
    assert int(ME) in sessions["drawn"]["participants"]  # the draw is made
    assert (await g("secret_santa_banned_pairs").find_one())["pairs"] == []
    kept = {where.rsplit(".", 1)[1] for where in report.kept}
    assert kept == {"infractions", "secret_santa_draw_results"}
    entries = await g("secret_santa_participants").find().to_list()
    assert [e["user_id"] for e in entries] == [int(OTHER)]
    global_entries = db.mongo_manager.get_global_collection("secret_santa_participants")
    assert await global_entries.count_documents({}) == 0

    usage = await db.mongo_manager.get_global_collection("ai_usage").find().to_list()
    assert [u["_id"] for u in usage] == ["2026-11-17:all"]
    assert report.total > 10


async def test_tricount_is_kept_while_a_balance_is_open_then_anonymised(mongo):
    g = mongo.guild_collection
    me, other = int(ME), int(OTHER)
    await g("tricount_groups").insert_one({"_id": "grp", "members": [me, other], "is_active": True})
    await g("tricount_expenses").insert_one(
        {"group_id": "grp", "amount": 10, "payer": me, "participants": [me, other], "added_by": me}
    )
    report = await UserDataRepository(ME).forget([mongo.guild_id])
    assert any(w.endswith(".tricount") for w in report.kept)
    assert (await g("tricount_groups").find_one())["members"] == [me, other]

    # Settled up: OTHER paid ME back.
    await g("tricount_expenses").insert_one(
        {"group_id": "grp", "amount": 5, "payer": other, "participants": [me], "kind": "transfer"}
    )
    report = await UserDataRepository(ME).forget([mongo.guild_id])
    assert not report.kept
    assert (await g("tricount_groups").find_one())["members"] == [other]
    expenses = await g("tricount_expenses").find().to_list()
    assert all(me not in e["participants"] and e["payer"] != me for e in expenses)


async def test_hooks_run_for_each_guild(mongo):
    calls = []

    async def hook(guild_id, user_id):
        calls.append((guild_id, user_id))
        return 2

    register_forget_hook("test", hook)
    try:
        report = await UserDataRepository(ME).forget([mongo.guild_id], include_global=False)
    finally:
        unregister_forget_hook("test")
    assert calls == [(mongo.guild_id, ME)]
    assert report.deleted[f"guild_{mongo.guild_id}.test"] == 2


def test_only_a_real_discord_id_reaches_a_field_path():
    for bad in ("1.2", "$x", "0123", "", "abc"):
        with pytest.raises(ValueError):
            user_id_of(bad)
    assert user_id_of(111) == "111"


async def test_departures_are_due_30_days_later_unless_cancelled(mongo):
    repo = DeparturesRepository()
    await repo.ensure_indexes()
    left = datetime(2026, 1, 1, tzinfo=UTC)
    await repo.schedule("1", ME, left)
    await repo.schedule("1", ME, left + timedelta(days=10))  # the first departure wins
    await repo.schedule("1", OTHER, left)
    await repo.schedule("2", ME, left)
    assert await repo.due(left + timedelta(days=29)) == []
    assert set(await repo.due(left + timedelta(days=30))) == {("1", ME), ("1", OTHER), ("2", ME)}
    assert await repo.cancel("1", OTHER) is True
    assert await repo.cancel_guild("2") == 1
    await repo.done("1", ME)
    assert await repo.due(left + timedelta(days=99)) == []


async def test_entering_a_giveaway_is_exported_and_withdrawn(mongo):
    """The giveaway's ``entrants`` named the member, and /mes-donnees missed them."""
    g = mongo.guild_collection
    await g("giveaways").insert_many(
        [
            {"_id": "open", "prize": "Un jeu", "entrants": [OTHER, ME], "winners": []},
            {"_id": "other", "prize": "Un livre", "entrants": [OTHER], "winners": []},
        ]
    )
    data = await UserDataRepository(ME).export([mongo.guild_id])
    entered = data["guilds"][mongo.guild_id]["giveaways"]
    assert [d["prize"] for d in entered] == ["Un jeu"]
    assert all("entrants" not in d for d in entered)  # never who else entered

    await UserDataRepository(ME).forget([mongo.guild_id])
    assert (await g("giveaways").find_one({"_id": "open"}))["entrants"] == [OTHER]
    assert (await g("giveaways").find_one({"_id": "other"}))["entrants"] == [OTHER]


# ── Every declared field, against a real deletion (P53) ─────────────────

# One document per collection naming ME in each field STORES declares, in the
# types the bot stores. Tricount is settled, and one Secret Santa is drawn.
NAMED: dict[str, dict] = {
    "xp": {"_id": ME},
    "xp_events": {"user_id": ME},
    "xp_monthly": {"_id": {"month": "2025-01", "user_id": ME}},
    "birthday": {"user": int(ME)},
    "task_reminders": {"user_id": ME},
    "zerator247_reminders": {"_id": ME},
    "reminders": {"_id": "2026-12-22 20:00:00", "user_ids": [int(OTHER), int(ME)]},
    "feur_stats": {"_id": f"user_{ME}"},
    "feur_events": {"user_id": ME},
    "users": {"_id": ME},
    "achievements": {"_id": f"{ME}:star", "user_id": ME},
    "welcome_greetings": {"_id": "g", "member_id": ME},
    "polls": {"author_id": ME, "votes": {ME: [0]}},
    "suggestions": {"author_id": ME, "decided_by": ME, "votes": {ME: "up"}},
    "playlistItemsFull": {"_id": "t", "added_by": ME},
    "votes": {"_id": "t", "added_by": ME, "votes": {ME: "conserver"}, "first_voters": [ME]},
    "addwithvotes": {"_id": "t", "author_id": int(ME), "votes": {ME: "yes"}},
    "ai_comparisons": {"asker_id": ME, "votes": {ME: "gpt"}},
    "starboard": {"_id": "m", "author_id": ME},
    "role_menus": {"created_by": ME},
    "confrerie_drafts": {"_id": "d", "submitter_id": int(ME)},
    "giveaways": {"host_id": ME, "winners": [ME], "entrants": [ME, OTHER]},
    "xp_seasons": {"top": [{"user_id": ME, "xp": 3}]},
    "tricount_groups": {"_id": "grp", "members": [int(ME), int(OTHER)], "creator": int(ME)},
    "tricount_expenses": {
        "group_id": "grp",
        "amount": 0,
        "payer": int(ME),
        "added_by": int(ME),
        "participants": [int(ME)],
    },
    "tricount_recurring": {
        "group_id": "grp",
        "payer": int(ME),
        "added_by": int(ME),
        "active": True,
    },
    "secret_santa_sessions": {
        "_id": "drawn",
        "participants": [int(ME)],
        "created_by": int(ME),
        "is_drawn": True,
    },
    "secret_santa_participants": {"_id": f"drawn:{ME}", "user_id": int(ME)},
    "secret_santa_banned_pairs": {"_id": "drawn", "pairs": [[int(ME), 3]]},
    "secret_santa_draw_results": {"_id": "drawn", "results": [[int(ME), 3], [3, int(ME)]]},
    "infractions": {"user_id": ME, "moderator_id": ME},
    "reports": {"author_id": ME, "handled_by": ME, "reporters": [{"user_id": ME}]},
}
# Not a guild's to seed here: another database, or data a hook deletes.
ELSEWHERE = {
    "ai_usage",
    "coloc_reminders",
    "member_purges",
    "spotify_vote_cooldowns",
    "dashboard_audit",
    "webui_sessions",
    "config_history",
}


def paths_naming(member: str, value, path: str = "") -> set[str]:
    """Where *value* names *member*, as STORES writes it: lists skipped, ``votes.*`` for a key."""
    if isinstance(value, dict):
        found = set()
        for key, inner in value.items():
            if member in key:
                found.add(f"{path}.*")
            found |= paths_naming(member, inner, f"{path}.{key}" if path else key)
        return found
    if isinstance(value, list):
        return set().union(*(paths_naming(member, inner, path) for inner in value))
    return {path} if member in str(value) else set()


async def fields_naming(mongo, member: str) -> set[tuple[str, str]]:
    guild_db = mongo.manager.get_guild_db(mongo.guild_id)
    return {
        (name, path)
        for name in await guild_db.list_collection_names()
        for doc in await guild_db[name].find().to_list()
        for path in paths_naming(member, doc)
    }


async def test_only_what_is_declared_kept_still_names_the_member(mongo):
    for name, doc in NAMED.items():
        await mongo.guild_collection(name).insert_one(dict(doc))
    await mongo.guild_collection("welcome_greetings").insert_one({"_id": "h", "greeters": [ME]})

    declared = {(name, path) for name in STORES if name not in ELSEWHERE for path in STORES[name]}
    assert await fields_naming(mongo, ME) == declared  # the seed covers the whole table

    report = await UserDataRepository(ME).forget([mongo.guild_id])
    left = await fields_naming(mongo, ME)
    assert left == {
        ("infractions", "user_id"),
        ("infractions", "moderator_id"),
        ("reports", "author_id"),
        ("reports", "handled_by"),
        ("secret_santa_sessions", "participants"),
        ("secret_santa_banned_pairs", "pairs"),
        ("secret_santa_draw_results", "results"),
    }
    assert all("kept" in STORES[name][path] for name, path in left)
    # Said to the member in words: no collection's name in the answer.
    assert "_" not in summary(report) and "reports" not in summary(report)

    g = mongo.guild_collection
    assert (await g("giveaways").find_one())["host_id"] == NOBODY
    assert (await g("suggestions").find_one())["decided_by"] == NOBODY
    assert (await g("addwithvotes").find_one())["author_id"] == 0
    recurring = await g("tricount_recurring").find_one()
    assert (recurring["payer"], recurring["added_by"], recurring["active"]) == (0, 0, False)
    # The others keep theirs.
    assert (await g("reminders").find_one())["user_ids"] == [int(OTHER)]


async def test_a_vote_reminder_time_goes_with_its_last_member(mongo):
    reminders = mongo.guild_collection("reminders")
    await reminders.insert_one({"_id": "2026-12-22 20:00:00", "user_ids": [int(ME)]})
    report = await UserDataRepository(ME).forget([mongo.guild_id])
    assert await reminders.count_documents({}) == 0
    assert report.deleted[f"guild_{mongo.guild_id}.reminders"] == 1


async def test_a_secret_santa_keeps_its_organiser_until_the_draw(mongo):
    sessions = mongo.guild_collection("secret_santa_sessions")
    await sessions.insert_one({"_id": "open", "participants": [], "created_by": int(ME)})
    report = await UserDataRepository(ME).forget([mongo.guild_id])
    assert (await sessions.find_one())["created_by"] == int(ME)
    assert report.kept == [f"guild_{mongo.guild_id}.secret_santa_sessions"]
    assert "que tu organises" in summary(report)

    await sessions.update_one({"_id": "open"}, {"$set": {"is_drawn": True}})
    report = await UserDataRepository(ME).forget([mongo.guild_id])
    assert (await sessions.find_one())["created_by"] == 0
    assert not report.kept


async def test_an_open_balance_keeps_the_recurring_expenses_too(mongo):
    g, me, other = mongo.guild_collection, int(ME), int(OTHER)
    await g("tricount_groups").insert_one({"_id": "grp", "members": [me, other], "creator": me})
    await g("tricount_expenses").insert_one(
        {"group_id": "grp", "amount": 10, "payer": me, "participants": [me, other], "added_by": me}
    )
    await g("tricount_recurring").insert_one({"payer": me, "added_by": me, "active": True})
    await UserDataRepository(ME).forget([mongo.guild_id])
    recurring = await g("tricount_recurring").find_one()
    assert recurring["active"] and recurring["payer"] == me
    assert (await g("tricount_groups").find_one())["creator"] == me


async def test_the_export_shows_the_new_fields_and_nobody_else(mongo):
    g = mongo.guild_collection
    await g("reminders").insert_one({"_id": "20:00", "user_ids": [int(OTHER), int(ME)]})
    await g("addwithvotes").insert_one({"_id": "t", "author_id": int(ME), "votes": {OTHER: "yes"}})
    await g("giveaways").insert_one(
        {"host_id": ME, "prize": "Un jeu", "entrants": [OTHER], "winners": [OTHER]}
    )
    await g("suggestions").insert_one(
        {"author_id": OTHER, "title": "Un bot", "decided_by": ME, "votes": {OTHER: "up"}}
    )
    await g("tricount_recurring").insert_one({"payer": int(ME), "added_by": int(ME)})
    await g("tricount_groups").insert_one({"name": "coloc", "creator": int(ME), "members": []})
    await g("secret_santa_sessions").insert_one(
        {"_id": "s", "created_by": int(ME), "participants": [int(OTHER)]}
    )
    await g("infractions").insert_one({"id": 1, "user_id": OTHER, "moderator_id": ME})
    await g("reports").insert_one({"author_id": OTHER, "handled_by": ME, "status": "warned"})
    await g("coloc_reminders").insert_one(
        {
            "_id": "current",
            "data": {"2026-12-22 20:00:00": {"NORMAL": [OTHER, ME], "HARDCORE": [OTHER]}},
            "ninja_users": [ME, OTHER],
            "ninja_strategies": {OTHER: "eco"},
        }
    )
    data = await UserDataRepository(ME).export([mongo.guild_id])
    mine = data["guilds"][mongo.guild_id]
    assert set(mine) == {
        "reminders",
        "addwithvotes",
        "giveaways",
        "suggestions",
        "tricount_recurring",
        "tricount_groups",
        "secret_santa_sessions",
        "infractions",
        "reports",
        "coloc_reminders",
    }
    assert mine["coloc_reminders"] == [
        {"reminders": {"2026-12-22 20:00:00": ["NORMAL"]}, "ninja_link": True}
    ]
    assert OTHER not in export_json(data).decode()
