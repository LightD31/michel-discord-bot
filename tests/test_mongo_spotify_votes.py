"""Spotify add-with-vote polls against a real MongoDB: one vote, one update (B06)."""

import asyncio

import pytest

from features.spotify.repository import SpotifyRepository

pytestmark = pytest.mark.mongo


async def test_withdrawing_a_vote_keeps_the_others(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    assert await repo.open_addwithvote("t1", {"deadline": 1.0, "votes": {"1": "yes"}})
    assert await repo.open_addwithvote("t2", {"deadline": 1.0, "votes": {}})

    await asyncio.gather(
        repo.save_addwithvote_vote("1", None, "t1"),
        repo.save_addwithvote_vote("2", "no", "t1"),
        repo.save_addwithvote_vote("3", "yes", "t2"),
    )

    data = await repo.load_addwithvote_data()
    assert data["t1"]["votes"] == {"2": "no"}
    assert data["t2"]["votes"] == {"3": "yes"}


async def test_a_vote_on_a_closed_poll_doesnt_bring_it_back(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await repo.open_addwithvote("t1", {"deadline": 1.0, "votes": {}})
    await repo.delete_addwithvote("t1")

    assert await repo.save_addwithvote_vote("2", "yes", "t1") is None
    assert await repo.save_addwithvote_vote("2", None, "t1") is None
    assert await repo.load_addwithvote_data() == {}


async def test_a_poll_is_opened_once(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    assert await repo.open_addwithvote("t1", {"deadline": 1.0, "votes": {"1": "yes"}})
    assert not await repo.open_addwithvote("t1", {"deadline": 9.0, "votes": {}})
    assert (await repo.get_addwithvote_doc("t1"))["deadline"] == 1.0


async def test_a_voter_id_must_be_a_discord_id(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    with pytest.raises(ValueError):
        await repo.save_addwithvote_vote("$where", "yes", "t1")


async def daily_votes(repo, *votes):
    """Store daily votes, oldest first: (voters, state)."""
    for day, (voters, state) in enumerate(votes, start=1):
        doc = {"date": f"2026-12-{day:02}", "votes": dict.fromkeys(voters, "conserver")}
        await repo.init_vote_doc(f"t{day}", doc | ({"state": state} if state else {}))


async def test_a_members_streak_stops_at_the_vote_they_missed(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await daily_votes(
        repo,
        ("12", "conservée"),
        ("2", "supprimée"),
        ("12", "conservée"),
        ("1", "supprimée"),
        ("12", None),  # tonight's, still open
    )
    assert await repo.votes_in_a_row("1") == 3
    assert await repo.votes_in_a_row("2") == 1
    assert await repo.votes_in_a_row("3") == 0


async def test_a_vote_that_never_closed_breaks_no_streak(mongo):
    """Its song left the playlist that evening: nobody had the time to vote."""
    repo = SpotifyRepository(mongo.guild_id)
    await daily_votes(repo, ("1", "conservée"), ("", None), ("1", "conservée"), ("1", None))
    assert await repo.votes_in_a_row("1") == 3


async def test_an_extended_vote_spares_only_those_who_had_voted(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await daily_votes(repo, ("12", "conservée"), ("1", None))
    await repo.keep_first_voters("t2")
    await repo.record_vote("t2", "2", "conserver")  # a day late
    await repo.keep_first_voters("t2")  # extended again: still the first day's
    assert (await repo.get_votes_doc("t2"))["first_voters"] == ["1"]
    assert await repo.votes_in_a_row("1") == 2
    assert await repo.votes_in_a_row("2") == 0

    await repo.set_vote_state("t2", "conservée")
    await repo.init_vote_doc("t3", {"date": "2026-12-04", "votes": {"1": "menfou", "2": "menfou"}})
    assert await repo.votes_in_a_row("1") == 3
    assert await repo.votes_in_a_row("2") == 1


async def test_an_extended_vote_nobody_voted_on_ends_every_streak(mongo):
    repo = SpotifyRepository(mongo.guild_id)
    await daily_votes(repo, ("1", "conservée"), ("", None))
    await repo.keep_first_voters("t2")
    assert (await repo.get_votes_doc("t2"))["first_voters"] == []
    assert await repo.votes_in_a_row("1") == 0


async def test_a_streak_is_asked_for_a_discord_id(mongo):
    with pytest.raises(ValueError):
        await SpotifyRepository(mongo.guild_id).votes_in_a_row("$where")
