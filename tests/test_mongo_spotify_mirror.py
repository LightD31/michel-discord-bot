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
    await repo.mark_mirror_synced("youtube", "digest", AT)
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
    await repo.mark_mirror_synced("youtube", "d", AT)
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
    await repo.mark_mirror_synced("youtube", "digest", AT)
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
