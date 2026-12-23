"""La série: the daily votes in a row (features/spotify/streak.py)."""

import pytest

from features.spotify.streak import VoteStreak, member_streak_line, streak_line, streak_over_line


def test_closed_votes_add_up_and_an_empty_evening_ends_the_streak():
    streak = VoteStreak.of({})
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        streak = streak.after(day, 3)
    assert (streak.current, streak.best) == (3, 3)

    streak = streak.after("2026-12-04", 0)
    assert (streak.current, streak.best) == (0, 3)

    streak = streak.after("2026-12-05", 4)
    assert (streak.current, streak.best) == (1, 3)


@pytest.mark.parametrize("votes", [1, 2])
def test_an_extended_vote_somebody_voted_on_holds_the_streak(votes):
    """Whoever voted on the first day did their part: the extension isn't on them."""
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert streak.after("2026-12-02", votes) == streak
    # Closed at last the evening after, it counts for one vote.
    assert streak.after("2026-12-02", votes).after("2026-12-03", 3).current == 6


@pytest.mark.parametrize("votes", [0, 1, 3])
def test_an_evening_counts_once(votes):
    """A run tried again after an outage, or a vote closed by hand the same day."""
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert streak.after("2026-12-01", votes) == streak


def test_evenings_without_a_vote_change_nothing():
    """No run closed a vote for a week: the next one carries on."""
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert streak.after("2026-12-08", 3).current == 6


def test_the_streak_survives_its_storage():
    streak = VoteStreak(current=5, best=9, day="2026-12-01")
    assert VoteStreak.of({"message_id": "9", **streak.fields()}) == streak


@pytest.mark.parametrize(
    ("current", "best", "line"),
    [
        (0, 41, None),
        (2, 41, None),
        (3, 41, "🔥 **3 votes d'affilée** sans un soir vide. Le record est à 41."),
        (41, 41, "🔥 **41 votes d'affilée** sans un soir vide. On n'a jamais fait mieux."),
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
        assert line == (
            "💔 Personne n'a voté : la série s'arrête à 23. On repart de zéro, sans rancune."
        )


def test_a_member_sees_their_streak_once_it_is_one():
    assert member_streak_line(2) is None
    assert member_streak_line(12) == "🔥 Ta série : **12 votes d'affilée**."
