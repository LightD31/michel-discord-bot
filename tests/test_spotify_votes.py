"""The Spotify polls' rules (features/spotify/votes.py), and the daily draw that used to spin."""

import importlib
import random
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from features.spotify.votes import (
    DailyTally,
    add_vote_deadline,
    add_vote_passes,
    daily_outcome,
    pick_vote_track,
    tally_add_votes,
    tally_daily_votes,
)
from src.core import clock

NAMES = {"1": "Jean"}


def test_the_daily_tally_counts_each_choice_and_names_voters():
    tally = tally_daily_votes({"1": "conserver", "2": "supprimer", "3": "menfou"}, NAMES)
    assert tally == DailyTally(conserver=1, supprimer=1, menfou=1, voters=["Jean", "2", "3"])
    assert tally.total == 3


@pytest.mark.parametrize(
    ("votes", "outcome"),
    [
        ({"1": "conserver", "2": "conserver"}, "extend"),  # 2 < MIN_VOTES
        ({"1": "supprimer", "2": "supprimer", "3": "conserver"}, "remove"),
        ({"1": "conserver", "2": "supprimer", "3": "menfou"}, "keep"),  # a tie keeps it
        ({"1": "menfou", "2": "menfou", "3": "menfou"}, "remove"),  # nobody took a side
        ({"1": "menfou", "2": "menfou", "3": "conserver"}, "keep"),
    ],
)
def test_the_daily_outcome(votes, outcome):
    assert daily_outcome(tally_daily_votes(votes, {})) == outcome


def test_the_draw_only_picks_tracks_never_voted_on():
    rng = random.Random(0)
    picks = {pick_vote_track(["a", "b", "c"], ["a", "c"], rng) for _ in range(20)}
    assert picks == {"b"}


def test_the_draw_gives_up_once_every_track_was_voted_on():
    assert pick_vote_track(["a", "b"], ["a", "b", "z"]) is None
    assert pick_vote_track([], []) is None


def test_the_add_poll_tally_mentions_unnamed_voters():
    assert tally_add_votes({"1": "yes", "2": "no", "3": "yes"}, NAMES) == (
        2,
        1,
        ["Jean", "<@2>", "<@3>"],
    )


def test_the_add_poll_needs_a_strict_majority():
    assert add_vote_passes(2, 1) and not add_vote_passes(1, 1)


@pytest.mark.parametrize(
    ("now", "deadline"),
    [
        (datetime(2026, 1, 1, 14, 0, 0), datetime(2026, 1, 2, 14, 0)),
        (datetime(2026, 1, 1, 14, 0, 1), datetime(2026, 1, 2, 15, 0)),
        (datetime(2026, 1, 1, 23, 30), datetime(2026, 1, 3, 0, 0)),
    ],
)
def test_the_add_poll_closes_on_the_first_full_hour_a_day_later(now, deadline):
    assert add_vote_deadline(now) == deadline


@pytest.fixture
def votes_mod(store_config):
    """The extension's daily vote module, imported against a minimal config."""
    store_config({"config": {}, "servers": {"1": {"moduleSpotify": {"enabled": True}}}})
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        sys.modules.pop(name)
    yield importlib.import_module("extensions.spotify.daily")
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        sys.modules.pop(name)


async def test_no_poll_opens_once_every_track_was_voted_on(votes_mod):
    """It used to redraw forever: the bot's loop hung on the daily vote."""

    class Repo:
        async def playlist_track_ids(self):
            return ["a", "b"]

        async def voted_track_ids(self):
            return ["a", "b"]

    saved: list[dict] = []

    async def save_voteinfos(server):
        saved.append(dict(server.vote_infos))

    harness = SimpleNamespace(save_voteinfos=save_voteinfos)
    harness._forget_daily_vote = lambda server: votes_mod.DailyVoteMixin._forget_daily_vote(
        harness, server
    )
    server = SimpleNamespace(
        guild_id="1",
        repo=Repo(),
        vote_infos={"message_id": "9", "track_id": "a"},
        daily_vote=True,
    )

    await votes_mod.DailyVoteMixin._start_new_vote(harness, server)

    assert saved == [
        {"message_id": None, "track_id": None, "extensions": 0, "reminder_message_id": None}
    ]


def test_the_extension_no_longer_tallies_on_its_own(votes_mod):
    assert not hasattr(votes_mod, "count_votes")


@pytest.mark.parametrize(("outcome", "state"), [("remove", "supprimée"), ("keep", "conservée")])
async def test_closing_the_daily_vote(votes_mod, monkeypatch, outcome, state):
    calls: list = []

    async def fake_embed_song(**kwargs):
        return kwargs["embedtype"], None

    async def fake_vote_embed(**kwargs):
        return kwargs["kind"]

    async def fake_edit(message, **kwargs):
        calls.append(("edit", kwargs["content"]))

    monkeypatch.setattr(votes_mod, "embed_song", fake_embed_song)
    monkeypatch.setattr(votes_mod, "embed_message_vote", fake_vote_embed)
    monkeypatch.setattr(votes_mod, "edit_message_if_changed", fake_edit)

    class Repo:
        async def remove_playlist_item(self, track_id, at):
            calls.append(("remove", track_id))

        async def set_vote_state(self, track_id, value):
            calls.append(("state", value))

    async def check_playlist(server):
        calls.append(("check",))

    harness = SimpleNamespace(_check_playlist_changes_for_server=check_playlist)
    server = SimpleNamespace(
        guild_id="1",
        repo=Repo(),
    )
    tally = tally_daily_votes({"1": "supprimer"}, {})

    await votes_mod.DailyVoteMixin._close_daily_vote(
        harness, server, object(), "t", {}, {}, tally, outcome
    )

    assert ("state", state) in calls
    removed = [c for c in calls if c[0] in ("remove", "check")]
    # Out of the playlist first; the copies follow.
    assert removed == ([("remove", "t"), ("check",)] if outcome == "remove" else [])


CLOSED = {"message_id": None, "track_id": None, "extensions": 0, "reminder_message_id": None}


def counted(streak, best=None):
    """The streak's fields in ``vote_infos`` after tonight's run."""
    today = clock.local_now().strftime("%Y-%m-%d")
    return {"streak": streak, "best_streak": best or streak, "streak_day": today}


def daily_harness(
    votes_mod,
    *,
    song,
    start_fails=False,
    daily_vote=True,
    spotify=None,
    unpin_fails=False,
    votes=None,
    embeds=(),
    message_gone=False,
    extensions=2,
    opened="2026-12-01",
):
    """A DailyVoteMixin stand-in around one guild whose daily vote is due (B07)."""
    events: list = []
    if votes is None:
        votes = {"1": "supprimer", "2": "supprimer", "3": "supprimer"}

    class Message:
        id = 9

        def __init__(self):
            self.embeds = list(embeds)

        async def unpin(self):
            events.append("unpin")
            if unpin_fails:
                raise ConnectionResetError(104, "Connection reset by peer")

    class Channel:
        _guild_id = "1"  # the server's

        async def fetch_message(self, message_id):
            return None if message_gone else Message()

    class Repo:
        async def get_votes_doc(self, track_id):
            return {"votes": votes, "date": opened}

        async def keep_first_voters(self, track_id):
            events.append("first voters")

        async def get_playlist_item(self, track_id):
            return song

    async def save_voteinfos(server):
        events.append(("saved", dict(server.vote_infos)))

    async def start_new_vote(server):
        events.append("start")
        if start_fails:
            raise RuntimeError("Spotify didn't answer")

    async def close(*args):
        events.append("close")

    async def nothing(*args):
        return None

    async def fetch_channel(cid):
        return Channel()

    harness = SimpleNamespace(
        bot=SimpleNamespace(fetch_channel=fetch_channel),
        ensure_state=nothing,
        save_voteinfos=save_voteinfos,
        _start_new_vote=start_new_vote,
        _close_daily_vote=close,
        _delete_low_vote_reminder=nothing,
        _next_vote_time=lambda: datetime(2026, 12, 2, 19, tzinfo=UTC),
    )
    harness._forget_daily_vote = lambda server: votes_mod.DailyVoteMixin._forget_daily_vote(
        harness, server
    )
    harness._unpin_daily_vote = lambda server, message: votes_mod.DailyVoteMixin._unpin_daily_vote(
        harness, server, message
    )
    server = SimpleNamespace(
        guild_id="1",
        channel_id="5",
        repo=Repo(),
        spotify=spotify,
        connected=spotify is not None,
        discord2name={},
        vote_infos={"message_id": "9", "track_id": "t", "extensions": extensions},
        daily_vote=daily_vote,
        shows_streak=True,
        shows_member_streaks=True,
        vote_reminder_every_days=0,
    )
    return harness, server, events


async def test_a_failed_opening_leaves_no_closed_vote_behind(votes_mod):
    """The closed vote stayed recorded: every later day read a deleted song and stopped."""

    async def track(track_id, market):
        return {}

    harness, server, events = daily_harness(
        votes_mod,
        song={"_id": "t", "added_by": "1"},
        start_fails=True,
        spotify=SimpleNamespace(track=track),
    )

    with pytest.raises(RuntimeError):
        await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)

    assert events == ["unpin", "close", ("saved", CLOSED | counted(0)), "start"]


async def test_a_deleted_poll_gives_way_to_the_next_vote(votes_mod):
    """Every later run failed on the missing message: no daily vote any more."""
    harness, server, events = daily_harness(
        votes_mod, song={"_id": "t", "added_by": "1"}, message_gone=True
    )
    await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)
    assert events == [("saved", CLOSED), "start"]


async def test_a_failed_unpin_still_closes_the_vote(votes_mod):
    """A retry finds the poll already unpinned; a leftover pin is only cosmetic."""

    async def track(track_id, market):
        return {}

    harness, server, events = daily_harness(
        votes_mod,
        song={"_id": "t", "added_by": "1"},
        unpin_fails=True,
        spotify=SimpleNamespace(track=track),
    )

    await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)

    assert events == ["unpin", "close", ("saved", CLOSED | counted(0)), "start"]


def retry_harness(votes_mod, *, outcomes):
    """A DailyVoteMixin stand-in whose daily runs end as *outcomes* say, in order."""
    runs: list = []
    scheduled: list = []

    async def ensure_state(server):
        return None

    async def run(server):
        runs.append(dict(server.vote_infos))
        outcome = outcomes[len(runs) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        server.vote_infos.update(outcome)

    harness = SimpleNamespace(
        ensure_state=ensure_state,
        _randomvote_for_server=run,
        _schedule_daily_retry=lambda server, due: scheduled.append(due),
    )
    server = SimpleNamespace(
        guild_id="1", vote_infos={"message_id": "9", "track_id": "t", "extensions": 3}
    )
    return harness, server, runs, scheduled


@pytest.mark.parametrize(
    ("error", "retried"),
    [(ConnectionResetError(104, "Connection reset by peer"), True), (KeyError("bug"), False)],
)
async def test_an_outage_schedules_a_retry_and_a_bug_does_not(votes_mod, error, retried):
    """2026-11-30: a connection reset left the day's vote undone until the next evening."""
    harness, server, _, scheduled = retry_harness(votes_mod, outcomes=[error])

    await votes_mod.DailyVoteMixin._run_daily_vote(harness, server)

    assert scheduled == ([("9", "t", 3)] if retried else [])


async def test_the_retry_runs_until_the_vote_goes_through(votes_mod, monkeypatch):
    monkeypatch.setattr(votes_mod, "DAILY_RETRY_DELAYS", (0, 0, 0))
    harness, server, runs, _ = retry_harness(
        votes_mod,
        outcomes=[ConnectionResetError(), {"message_id": "10", "track_id": "u", "extensions": 0}],
    )

    await votes_mod.DailyVoteMixin._retry_daily_vote(harness, server, ("9", "t", 3))

    assert len(runs) == 2


async def test_a_server_deleted_while_waiting_is_not_run_again(
    votes_mod, monkeypatch, store_config
):
    monkeypatch.setattr(votes_mod, "DAILY_RETRY_DELAYS", (0,))
    harness, server, runs, _ = retry_harness(votes_mod, outcomes=[{}])
    store_config({"config": {}, "servers": {}})

    await votes_mod.DailyVoteMixin._retry_daily_vote(harness, server, ("9", "t", 3))

    assert runs == []


@pytest.mark.parametrize(
    ("now", "runs_again"),
    [
        ({"message_id": "9", "track_id": "t", "extensions": 3}, True),  # still due
        ({"message_id": None, "track_id": None, "extensions": 0}, True),  # closed, none opened
        ({"message_id": "10", "track_id": "u", "extensions": 0}, False),  # /nextvote since
        ({"message_id": "9", "track_id": "t", "extensions": 4}, False),  # extended already
    ],
)
async def test_the_retry_runs_only_while_the_vote_is_still_due(
    votes_mod, monkeypatch, now, runs_again
):
    monkeypatch.setattr(votes_mod, "DAILY_RETRY_DELAYS", (0,))
    harness, server, runs, _ = retry_harness(votes_mod, outcomes=[{}])
    server.vote_infos = dict(now)

    await votes_mod.DailyVoteMixin._retry_daily_vote(harness, server, ("9", "t", 3))

    assert bool(runs) is runs_again


async def test_a_vote_whose_song_is_gone_opens_the_next_one(votes_mod):
    harness, server, events = daily_harness(votes_mod, song=None)

    await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)

    assert events == [("saved", CLOSED), "start"]


async def test_a_vote_on_a_poll_whose_record_is_gone_says_it_is_over(votes_mod, monkeypatch):
    """``record_vote`` answers ``None`` once the record is gone: the click used to raise."""
    from discord_fakes import FakeChannel, FakeCtx, FakeGuild, FakeMember, FakeMessage

    from src.discord_ext.look import card

    class Cooldown:
        async def is_on_cooldown(self, user_id):
            return False

        async def record(self, user_id):
            return None

    class Repo:
        async def record_vote(self, track_id, user_id, vote):
            return None

    monkeypatch.setattr(votes_mod, "vote_cooldown", Cooldown())
    guild = FakeGuild()
    server = SimpleNamespace(
        guild_id=str(guild.id), repo=Repo(), vote_infos={"message_id": "9", "track_id": "a"}
    )

    async def ensure_state(s):
        return None

    harness = SimpleNamespace(get_server=lambda gid: server, ensure_state=ensure_state)
    poll = FakeMessage(9, content="", embeds=[card("moduleSpotify", title="Vote")])
    channel = guild.add_channel(FakeChannel(10))
    ctx = FakeCtx(
        FakeMember(guild=guild), channel, message=poll, custom_id="spotify_vote:conserver"
    )

    await votes_mod.DailyVoteMixin.on_daily_vote.callback(harness, ctx)

    assert len(ctx.replies) == 1 and ctx.replies[0].get("ephemeral")
    assert "terminé" in str(ctx.replies[0])


async def test_without_a_daily_vote_none_opens(votes_mod):
    """P28: ``voteEnabled`` off and no vote open: the daily run does nothing."""
    harness, server, events = daily_harness(
        votes_mod, song={"_id": "t", "added_by": "1"}, daily_vote=False
    )
    server.vote_infos = {"message_id": None, "track_id": None}
    await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)
    assert events == []


async def test_switched_off_the_open_vote_ends_and_no_other_opens(votes_mod):
    """The vote that was open goes to its end; ``_start_new_vote`` then opens nothing."""

    class Repo:
        async def playlist_track_ids(self):
            raise AssertionError("no track is drawn without a daily vote")

    server = SimpleNamespace(guild_id="1", repo=Repo(), vote_infos={}, daily_vote=False)
    await votes_mod.DailyVoteMixin._start_new_vote(SimpleNamespace(), server)


@pytest.mark.parametrize(("stored", "expected"), [({"voteEnabled": True}, True), ({}, False)])
def test_the_daily_vote_follows_its_switch(votes_mod, store_config, stored, expected):
    store_config({"config": {}, "servers": {"1": {"moduleSpotify": {"enabled": True, **stored}}}})
    common = importlib.import_module("extensions.spotify._common")
    assert common.ServerData("1").daily_vote is expected


def poll_embed(title_value):
    from src.discord_ext.look import card

    embed = card("moduleSpotify", "warning", title="Vote ouvert")
    embed.add_field(name="Titre", value=title_value, inline=True)
    return embed


@pytest.mark.parametrize(
    ("title", "fetched", "sent_file"),
    [
        ("[BANG!!!](https://s/t)", True, True),  # posted without its extract: tried again
        ("[BANG!!!](https://s/t)\n([Écouter un extrait](https://p/1))", False, False),
    ],
)
async def test_an_extended_vote_gets_the_extract_it_was_posted_without(
    votes_mod, monkeypatch, title, fetched, sent_file
):
    """A vote opened right after an outage went out without its extract, for good."""
    import extensions.spotify._embeds as embeds

    fetches: list = []
    edits: list = []

    async def fetch_audio_preview(track_id):
        fetches.append(track_id)
        return "https://p/2", "preview.mp3"

    async def fake_edit(message, **kwargs):
        edits.append(kwargs)

    async def track(track_id, market):
        return {}

    monkeypatch.setattr(embeds, "fetch_audio_preview", fetch_audio_preview)
    monkeypatch.setattr(votes_mod, "edit_message_if_changed", fake_edit)
    harness, server, events = daily_harness(
        votes_mod,
        song={"_id": "t", "added_by": "1"},
        spotify=SimpleNamespace(track=track),
        votes={"1": "conserver"},
        embeds=[poll_embed(title)],
    )

    await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)

    assert fetches == (["t"] if fetched else [])
    (edit,) = edits
    assert edit["files"] == (["preview.mp3"] if sent_file else None)
    (field,) = [f for f in edit["embeds"][0].fields if f.name == "Titre"]
    assert field.value.count("Écouter un extrait") == 1
    assert ("https://p/2" in field.value) == fetched
    assert server.vote_infos["extensions"] == 3


@pytest.fixture
def extended(votes_mod, monkeypatch):
    """Run the daily vote for a poll short of votes, in a streak of 23."""

    async def fake_edit(message, **kwargs):
        edits.append(kwargs["content"])

    async def no_preview(embed, track_id):
        return None

    async def track(track_id, market):
        return {}

    edits: list = []
    monkeypatch.setattr(votes_mod, "edit_message_if_changed", fake_edit)
    monkeypatch.setattr(votes_mod, "add_missing_preview", no_preview)

    def make(**kwargs):
        harness, server, events = daily_harness(
            votes_mod,
            song={"_id": "t", "added_by": "1"},
            spotify=SimpleNamespace(track=track),
            votes={"1": "conserver"},
            embeds=[poll_embed("BANG!!!")],
            extensions=0,
            **kwargs,
        )
        server.vote_infos.update({"streak": 23, "best_streak": 41, "streak_day": "2026-01-01"})
        run = lambda: votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)  # noqa: E731
        return run, server, events

    return make, edits


async def test_an_extension_ends_the_streak_and_says_so_once(extended):
    make, edits = extended
    run, server, _ = make()
    await run()
    server.vote_infos["streak_day"] = "2026-01-02"  # the evening after, short of votes again
    await run()
    assert server.vote_infos.items() >= counted(0, 41).items()
    assert "La série s'arrête à 23." in edits[0]
    assert "série" not in edits[1]


async def test_who_voted_in_time_is_kept_at_the_first_extension_alone(extended):
    make, _ = extended
    run, server, events = make()
    await run()
    await run()
    assert events.count("first voters") == 1


async def test_a_vote_opened_the_same_day_costs_no_member_their_streak(extended):
    """``/nextvote`` run twice: the vote it opened is extended before anyone could vote."""
    make, _ = extended
    run, _, events = make(opened=clock.local_now().strftime("%Y-%m-%d"))
    await run()
    assert "first voters" not in events


@pytest.mark.parametrize(("server_wide", "members"), [(True, False), (False, True)])
async def test_each_streak_has_its_own_switch(extended, server_wide, members):
    make, edits = extended
    run, server, events = make()
    server.shows_streak, server.shows_member_streaks = server_wide, members
    await run()
    assert ("La série" in edits[0]) is server_wide
    assert ("first voters" in events) is members


async def test_a_closing_tried_again_counts_the_evening_once(votes_mod):
    async def track(track_id, market):
        return {}

    harness, server, events = daily_harness(
        votes_mod,
        song={"_id": "t", "added_by": "1"},
        spotify=SimpleNamespace(track=track),
        extensions=0,
    )
    server.vote_infos.update({"streak": 4, "best_streak": 4, "streak_day": "2026-01-01"})
    close = harness._close_daily_vote

    async def outage(*args):
        raise ConnectionResetError(104, "Connection reset by peer")

    harness._close_daily_vote = outage
    with pytest.raises(ConnectionResetError):
        await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)
    harness._close_daily_vote = close
    await votes_mod.DailyVoteMixin._randomvote_for_server(harness, server)

    assert events[-2:] == [("saved", CLOSED | counted(5)), "start"]


@pytest.mark.parametrize(
    ("streak", "switched_on", "shown"), [(2, True, False), (23, True, True), (23, False, False)]
)
async def test_a_new_vote_shows_the_streak(votes_mod, monkeypatch, streak, switched_on, shown):
    sent: list = []

    async def nothing(*args, **kwargs):
        return None

    async def fake_embed_song(**kwargs):
        return "embed", None

    async def track_of(server, song):
        return {"name": "BANG!!!", "artists": [{"name": "AJR"}]}

    class Channel:
        async def send(self, **kwargs):
            sent.append(kwargs["content"])
            return SimpleNamespace(id=10, pin=nothing)

        purge = nothing

    async def fetch_guild_channel(*args):
        return Channel()

    class Repo:
        async def playlist_track_ids(self):
            return ["t"]

        async def voted_track_ids(self):
            return []

        async def get_playlist_item(self, track_id):
            return {"_id": "t", "added_by": "1"}

        init_vote_doc = nothing

    monkeypatch.setattr(votes_mod, "embed_song", fake_embed_song)
    monkeypatch.setattr(votes_mod, "track_of", track_of)
    monkeypatch.setattr(votes_mod, "fetch_guild_channel", fetch_guild_channel)
    kept = {"streak": streak, "best_streak": 41, "streak_day": "2026-12-01"}
    server = SimpleNamespace(
        guild_id="1",
        channel_id="5",
        repo=Repo(),
        vote_infos=dict(kept),
        daily_vote=True,
        shows_streak=switched_on,
    )
    harness = SimpleNamespace(
        bot=None,
        save_voteinfos=nothing,
        _next_vote_time=lambda: datetime(2026, 12, 2, 19, tzinfo=UTC),
    )

    await votes_mod.DailyVoteMixin._start_new_vote(harness, server)

    assert ("🔥 **23 votes d'affilée**" in sent[0]) is shown
    assert server.vote_infos["message_id"] == "10"
    assert server.vote_infos.items() >= kept.items()
