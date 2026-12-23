"""Spotify vote reminders against a real MongoDB: only what changed is written (P53).

Every minute used to empty the collection and insert the reminders again, one by
one: a stop in between lost the rest, and a purged server's database came back.
"""

import importlib
import sys
from datetime import timedelta

import pytest
from pymongo.errors import BulkWriteError

from features.spotify.repository import SpotifyRepository
from features.userdata import UserDataRepository
from src.core import clock
from src.core.errors import DatabaseError

pytestmark = pytest.mark.mongo

ME, OTHER = 111111111111111111, 222222222222222222


def forget_modules():
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]


@pytest.fixture
def spotify(mongo, store_config):
    """The extension's module, with the module on in the test's guild."""
    store_config({"config": {}, "servers": {mongo.guild_id: {"moduleSpotify": {"enabled": True}}}})
    forget_modules()
    yield importlib.import_module("extensions.spotify")
    forget_modules()


def extension(spotify, mongo):
    ext = object.__new__(spotify.SpotifyExtension)
    ext.bot = None
    ext._daily_retries = {}
    return ext, spotify.SERVERS[mongo.guild_id]


async def stored(mongo) -> dict[str, list[int]]:
    docs = await mongo.guild_collection("reminders").find().to_list()
    return {doc["_id"]: doc["user_ids"] for doc in docs}


async def test_a_save_stopped_halfway_loses_no_reminder(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    before = {"day1 20:00": [1], "day1 21:00": [2], "day1 22:00": [3]}
    await repo.save_reminders(before, [])
    # The second write fails: MongoDB refuses the same member at two times.
    await mongo.guild_collection("reminders").create_index("user_ids", unique=True)
    with pytest.raises((DatabaseError, BulkWriteError)):
        await repo.save_reminders({"day2 20:00": [4], "day2 21:00": [2]}, list(before))
    assert await stored(mongo) == {**before, "day2 20:00": [4]}


async def test_a_minute_with_nothing_due_writes_nothing(mongo, spotify):
    ext, server = extension(spotify, mongo)
    later = clock.next_at_local(20, 0)
    server.loaded = True
    server.reminders = {later: {ME, OTHER}}
    await ext.save_reminders(server)
    # A mark of ours: it goes if the document is deleted, or written whole.
    reminders = mongo.guild_collection("reminders")
    await reminders.update_many({}, {"$set": {"user_ids": ["untouched"]}})
    await ext._reminder_check_for_server(server)
    assert list((await stored(mongo)).values()) == [["untouched"]]


async def test_a_due_reminder_moves_to_the_next_day(mongo, spotify):
    ext, server = extension(spotify, mongo)
    due, later = clock.next_at_local(20, 0) - timedelta(days=1), clock.next_at_local(21, 0)
    server.reminders = {due: {ME}, later: {OTHER}}
    await ext.save_reminders(server)
    await ext.load_reminders(server)
    server.loaded = True

    await ext._reminder_check_for_server(server)
    after = await stored(mongo)
    assert sorted(after.values()) == [[ME], [OTHER]]
    await ext.load_reminders(server)
    assert {at.astimezone(clock.LOCAL_TZ).hour: ids for at, ids in server.reminders.items()} == {
        20: {ME},
        21: {OTHER},
    }
    assert min(server.reminders) > clock.now()


async def test_a_forgotten_member_stays_forgotten_at_the_next_save(mongo, spotify):
    ext, server = extension(spotify, mongo)
    alone, shared = clock.next_at_local(20, 0), clock.next_at_local(21, 0)
    server.loaded = True
    server.reminders = {alone: {ME}, shared: {ME, OTHER}}
    await ext.save_reminders(server)

    for task in (
        ext.check_playlist_changes,
        ext.randomvote,
        ext.reminder_check,
        ext.check_for_end,
        ext.new_titles_playlist,
        ext.mirror_playlists,
        ext.check_login,
    ):
        task.start = lambda: None  # only the hook matters here
    await spotify.SpotifyExtension.on_startup.callback(ext)
    try:
        report = await UserDataRepository(ME).forget([mongo.guild_id])
    finally:
        await ext.async_drop()
    assert report.deleted[f"guild_{mongo.guild_id}.reminders"] == 2
    server.reminders.setdefault(alone, set()).add(OTHER)  # someone picks the same time
    await ext.save_reminders(server)
    assert list((await stored(mongo)).values()) == [[OTHER], [OTHER]]


@pytest.mark.parametrize(
    "task",
    [
        "check_playlist_changes",
        "randomvote",
        "reminder_check",
        "check_for_end",
        "new_titles_playlist",
        "mirror_playlists",
        "check_login",
    ],
)
async def test_a_purged_server_leaves_no_database_behind(mongo, spotify, store_config, task):
    """Its reminders, still in memory, were saved a minute later: member ids came back."""
    ext, server = extension(spotify, mongo)
    server.loaded = True
    server.reminders = {clock.next_at_local(20, 0) - timedelta(days=1): {ME}}
    await ext.save_reminders(server)
    assert mongo.guild_id in await mongo.manager.guild_ids_with_data()

    store_config({"config": {}, "servers": {}})
    await mongo.manager.drop_guild_database(mongo.guild_id)
    await getattr(spotify.SpotifyExtension, task).callback(ext)
    await ext.forget_member_reminders(mongo.guild_id, str(OTHER))
    assert mongo.guild_id not in await mongo.manager.guild_ids_with_data()
