"""La série: the daily votes in a row (features/spotify/streak.py)."""

import pytest

from features.spotify.streak import (
    VoteStreak,
    member_streak_line,
    streak_line,
    streak_over_line,
    with_past_votes,
)


def test_votes_closed_in_time_add_up_and_an_extended_one_ends_the_streak():
    streak = VoteStreak.of({})
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        streak = streak.after(day, in_time=True)
    assert (streak.current, streak.best) == (3, 3)

    streak = streak.after("2026-12-04", in_time=False)
    assert (streak.current, streak.best) == (0, 3)

    streak = streak.after("2026-12-05", in_time=True)
    assert (streak.current, streak.best) == (1, 3)


@pytest.mark.parametrize("in_time", [True, False])
def test_an_evening_counts_once(in_time):
    """A run tried again after an outage, or a vote closed by hand the same day."""
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert streak.after("2026-12-01", in_time=in_time) == streak


def test_evenings_without_a_vote_change_nothing():
    """No run closed a vote for a week: the next one carries on."""
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert streak.after("2026-12-08", in_time=True).current == 6


def test_the_streak_survives_its_storage():
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert VoteStreak.of({"message_id": "9", **streak.fields()}) == streak


@pytest.mark.parametrize(
    ("current", "best", "line"),
    [
        (0, 41, None),
        (2, 41, None),
        (3, 41, "🔥 **3 votes d'affilée** sans prolongation. Le record est à 41."),
        (41, 41, "🔥 **41 votes d'affilée** sans prolongation. On n'a jamais fait mieux."),
    ],
)
def test_the_line_under_a_new_vote(current, best, line):
    assert streak_line(VoteStreak(current=current, best=best)) == line


@pytest.mark.parametrize(
    ("before", "after", "said"), [(23, 0, True), (2, 0, False), (0, 0, False), (23, 23, False)]
)
def test_only_a_streak_that_was_shown_is_mourned(before, after, said):
    line = streak_over_line(VoteStreak(current=before), VoteStreak(current=after))
    assert (line is not None) is said
    if line:
        assert line == ("💔 La série s'arrête à 23. On repart de zéro, sans rancune.")


def test_a_member_sees_their_streak_once_it_is_one():
    assert member_streak_line(2) is None
    assert member_streak_line(12) == "🔥 Ta série : **12 votes d'affilée**."


def past(*days, unclosed=()):
    """Votes opened on *days* of December, all closed but those in *unclosed*."""
    return [
        {"_id": f"t{day}", "date": f"2026-12-{day:02}"}
        | ({} if day in unclosed else {"state": "conservée"})
        for day in days
    ]


OPEN = {"track_id": "t9", "extensions": 0}


@pytest.mark.parametrize(
    ("votes", "current", "best"),
    [
        (past(5, 6, 7, 8, 9, unclosed=[9]), 4, 4),
        # The 3rd's was extended (the next one opened two evenings later).
        (past(1, 2, 3, 5, 6, 7, 8, 9, unclosed=[9]), 4, 4),
        (past(1, 2, 3, 4, 5, 8, 9, unclosed=[9]), 1, 4),
        # The 7th's song left the playlist: neither counted nor held against anyone.
        (past(5, 6, 7, 8, 9, unclosed=[7, 9]), 3, 3),
        # Closed by hand the day it opened.
        ([*past(7, 8, 9, unclosed=[9]), {"_id": "x", "date": "2026-12-08", "state": "s"}], 2, 2),
        # A record without a usable date isn't a daily vote.
        ([*past(7, 8, 9, unclosed=[9]), {"_id": "x"}, {"_id": "y", "date": "hier"}], 2, 2),
        ([], 0, 0),
    ],
)
def test_past_votes_tell_the_streak(votes, current, best):
    streak = with_past_votes(OPEN, reversed(votes))
    assert (streak.current, streak.best) == (current, best)


@pytest.mark.parametrize(
    ("days", "current"),
    [
        ((5, 6, 18, 19), 3),  # the login ended before the 7th's vote could close
        ((5, 6, 7, 18, 19), 4),  # or just after
        ((5, 6, 17, 18), 3),  # connected again on the last evening
        ((5, 6, 19, 20), 1),  # the 18th could close it, and extended it
        ((5, 6, 9, 10), 1),  # a gap that ends during the outage isn't the outage's
    ],
)
def test_the_december_outage_ends_no_streak(days, current):
    votes = past(*days, unclosed=days[-1:])
    streak = with_past_votes({"track_id": f"t{days[-1]}"}, votes)
    assert streak.current == current


def test_an_open_vote_already_extended_has_ended_the_streak():
    votes = past(6, 7, 8, 9, unclosed=[9])
    streak = with_past_votes(OPEN | {"extensions": 1}, votes)
    assert (streak.current, streak.best) == (0, 3)


def test_the_evening_already_counted_isnt_counted_twice():
    """Counted the evening the open vote opened: a run tried again then adds nothing."""
    streak = with_past_votes(OPEN, past(7, 8, 9, unclosed=[9]))
    assert streak.after("2026-12-09", in_time=True).current == 2
    assert streak.after("2026-12-10", in_time=True).current == 3


def test_a_record_already_stored_is_kept():
    infos = OPEN | {"streak": 1, "best_streak": 12, "streak_day": "2026-12-09"}
    streak = with_past_votes(infos, past(7, 8, 9, unclosed=[9]))
    assert streak == VoteStreak(current=2, best=12, day="2026-12-09")
