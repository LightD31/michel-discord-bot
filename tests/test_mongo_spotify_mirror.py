"""The playlist copies' state against a real MongoDB (features/spotify/repository.py)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from features.spotify.mirror import MirrorTrack
from features.spotify.repository import SpotifyRepository

pytestmark = pytest.mark.mongo

AT = datetime(2026, 12, 17, 20, 0, tzinfo=UTC)


async def test_a_search_result_is_one_document_per_service_and_track(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    track = MirrorTrack("sp1", "Song", ("A", "B"))
    await asyncio.gather(
        repo.save_mirror_match("youtube", track, None, AT),
        repo.save_mirror_match("youtube", track, "vid", None),
        repo.save_mirror_match("deezer", track, "123", None),
    )
    youtube = await repo.mirror_matches("youtube")
    assert set(youtube) == {"sp1"} and youtube["sp1"]["searches"] == 2
    assert youtube["sp1"]["name"] == "Song" and youtube["sp1"]["artists"] == ["A", "B"]
    assert (await repo.mirror_matches("deezer"))["sp1"]["target_id"] == "123"


async def test_a_new_playlist_is_copied_from_scratch(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.set_mirror_playlist("youtube", "acc", "Compte", "pl1")
    await repo.mark_mirror_synced("youtube", "digest", AT, version="v", placed=[])
    await repo.set_mirror_playlist("youtube", "acc2", "Autre", "pl2")
    state = await repo.mirror_state("youtube")
    assert state["playlist_id"] == "pl2" and state["account_name"] == "Autre"
    assert "synced" not in state and "checked_at" not in state


async def test_forgetting_a_deleted_playlist_spares_its_replacement(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.set_mirror_playlist("deezer", "u", "U", "pl2")
    await repo.forget_mirror_playlist("deezer", "pl1")  # a late run on the old one
    assert (await repo.mirror_state("deezer"))["playlist_id"] == "pl2"
    await repo.forget_mirror_playlist("deezer", "pl2")
    assert "playlist_id" not in await repo.mirror_state("deezer")


async def test_a_successful_run_clears_the_last_error(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.record_mirror_error("youtube", "x" * 500, AT)
    error = (await repo.mirror_state("youtube"))["last_error"]
    assert len(error["message"]) == 300 and error["at"] == AT
    await repo.pause_mirror("youtube", AT + timedelta(hours=8))
    await repo.set_mirror_account_name("youtube", "Chaîne")
    await repo.mark_mirror_synced("youtube", "d", AT, version=None, placed=["a"])
    state = await repo.mirror_state("youtube")
    assert "last_error" not in state
    assert state["paused_until"] == AT + timedelta(hours=8)
    assert state["account_name"] == "Chaîne"


async def test_an_isrc_is_written_once(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.add_playlist_item({"_id": "sp1", "name": "Song"})
    await asyncio.gather(
        repo.set_playlist_isrc("sp1", "FRUM70902424"),
        repo.set_playlist_isrc("sp1", "GBDUW0000053"),
    )
    assert (await repo.get_playlist_item("sp1"))["isrc"] in {"FRUM70902424", "GBDUW0000053"}
    await repo.set_playlist_isrc("sp1", "USXXX0000000")
    assert (await repo.get_playlist_item("sp1"))["isrc"] != "USXXX0000000"


async def test_an_admins_choice_retires_the_match_it_replaces(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    track = MirrorTrack("sp1", "Song", ("A",))
    await repo.save_mirror_match("youtube", track, "auto", None)
    await repo.set_manual_mirror_match("youtube", track, "mine")
    await repo.set_manual_mirror_match("youtube", track, "mine")  # the same again
    await repo.set_manual_mirror_match("youtube", track, None)
    doc = (await repo.mirror_matches("youtube"))["sp1"]
    assert doc["manual"] is True and doc["target_id"] is None and doc["retry_at"] is None
    assert sorted(doc["retired"]) == ["auto", "mine"]

    fresh = MirrorTrack("sp2", "Other", ())
    await repo.set_manual_mirror_match("deezer", fresh, "42")
    doc = (await repo.mirror_matches("deezer"))["sp2"]
    assert doc["target_id"] == "42" and doc["retired"] == [] and doc["name"] == "Other"


async def test_a_changed_match_makes_the_copy_stale(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.set_mirror_playlist("youtube", "acc", "Compte", "pl1")
    await repo.mark_mirror_synced("youtube", "digest", AT, version="v", placed=[])
    await repo.mark_mirror_stale("youtube")
    state = await repo.mirror_state("youtube")
    assert "synced" not in state and state["playlist_id"] == "pl1"


async def test_an_ended_login_is_kept_until_it_works_again(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.clear_mirror_login_ended("deezer")  # nothing known: no document made
    assert await repo.mirror_state("deezer") is None
    await repo.set_mirror_playlist("deezer", "u", "U", "pl")
    await repo.set_mirror_login_ended("deezer", AT, told=False)
    await repo.set_mirror_login_ended("deezer", AT, told=True)
    assert (await repo.mirror_state("deezer"))["login_ended"] == {"at": AT, "told": True}
    await repo.clear_mirror_login_ended("deezer")
    state = await repo.mirror_state("deezer")
    assert "login_ended" not in state and state["playlist_id"] == "pl"


async def test_a_song_leaves_once_and_its_date_is_kept(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.add_playlist_item({"_id": "a", "name": "A", "duration_ms": 1000})
    await repo.add_playlist_item({"_id": "b", "name": "B", "duration_ms": 2500})
    assert await repo.playlist_totals() == (2, 3500)
    gone = await asyncio.gather(*(repo.remove_playlist_item("a", AT) for _ in range(3)))
    assert [doc["name"] for doc in gone if doc] == ["A"]
    assert await repo.removed_songs() == {"a": AT} and await repo.playlist_totals() == (1, 2500)
    # A date already known isn't replaced by "before the dates were kept".
    later = AT + timedelta(hours=1)
    await repo.record_past_removals({"a", "old"}, later)
    assert await repo.removed_songs() == {"a": AT, "old": later}
    # What the bot put on a copy meanwhile moves it forward only, and adds none.
    await repo.postpone_removals(["a", "old", "never"], AT + timedelta(minutes=5))
    assert await repo.removed_songs() == {"a": AT + timedelta(minutes=5), "old": later}


async def test_an_empty_playlist_has_no_length(mongo):
    assert await SpotifyRepository(mongo.guild_id).playlist_totals() == (0, 0)


async def test_the_puts_are_counted_until_the_song_shows(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.set_mirror_playlist("spotify", "", "", "p1")
    await repo.record_mirror_puts("spotify", {"a": 1, "b": 2}, [], AT)
    await repo.record_mirror_puts("spotify", {"a": 2}, ["a", "b"], AT)
    assert (await repo.mirror_state("spotify"))["puts"] == {"a": {"n": 2, "at": AT}}
    await repo.record_mirror_puts("spotify", {}, [], AT)  # nothing to say
    await repo.suspect_mirror_loss("spotify", 3)
    state = await repo.mirror_state("spotify")
    assert state["suspect"] == 3
    await repo.mark_mirror_synced("spotify", "d", AT, version="v", placed=["a"])
    state = await repo.mirror_state("spotify")
    assert "suspect" not in state and (state["version"], state["placed"]) == ("v", ["a"])
    # Another playlist starts from nothing.
    await repo.set_mirror_playlist("spotify", "", "", "p2")
    assert set(await repo.mirror_state("spotify")) == {
        "_id",
        "account_id",
        "account_name",
        "playlist_id",
    }


async def test_a_cover_is_kept_once(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.add_playlist_item({"_id": "a"})
    await repo.add_playlist_item({"_id": "b", "image": "mine"})
    await repo.set_playlist_images({"a": "new", "b": "new", "gone": "new"})
    images = {k: v["image"] for k, v in (await repo.find_playlist_items({})).items()}
    assert images == {"a": "new", "b": "mine"}


async def test_a_song_is_known_by_its_french_id_too(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.add_playlist_item({"_id": "own"})
    await repo.add_playlist_item({"_id": "b", "id_fr": "old"})
    await repo.set_french_ids({"own": "fr", "b": None, "gone": "x"})
    assert (await repo.song_known_as("fr"))["_id"] == "own"
    assert (await repo.song_known_as("own"))["_id"] == "own"
    assert await repo.song_known_as("old") is None and await repo.song_known_as("x") is None
