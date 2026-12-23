"""La série: how many daily votes in a row, for the server and for each member.

Two streaks, each with its own switch on the dashboard:

* the server's grows when a vote closes on its first evening, with
  :data:`~features.spotify.vote_reminder.MIN_VOTES` votes or more. A vote
  extended for lack of them ends it, and doesn't start the next one. Kept with
  the open poll, in ``vote_infos``;
* a member's is the votes they took part in, in time, without missing one. When
  a vote is extended, whoever hadn't voted by its first evening loses theirs;
  those who had keep it. Counted from the votes already stored
  (``SpotifyRepository.votes_in_a_row``) and shown to them alone.

An evening with nothing to close (every song voted on, the daily vote off, the
song gone) changes neither.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

#: The streak is shown from this many votes on: before that, it isn't one yet.
SHOWN_FROM = 3

#: First and last evenings no vote could close: Spotify had ended the login
#: (``extensions/spotify/account.py``). Known only here: past votes don't say it.
OUTAGE = (date(2026, 12, 7), date(2026, 12, 17))


@dataclass(frozen=True)
class VoteStreak:
    """The votes in a row, the server's best, and the last evening that changed them."""

    current: int = 0
    best: int = 0
    day: str | None = None

    @classmethod
    def of(cls, vote_infos: Mapping[str, Any]) -> VoteStreak:
        """The streak stored in *vote_infos* (none yet on a server that never had one)."""
        return cls(
            current=int(vote_infos.get("streak") or 0),
            best=int(vote_infos.get("best_streak") or 0),
            day=vote_infos.get("streak_day"),
        )

    def fields(self) -> dict[str, Any]:
        """What ``vote_infos`` keeps of it."""
        return {"streak": self.current, "best_streak": self.best, "streak_day": self.day}

    def after(self, day: str, *, in_time: bool) -> VoteStreak:
        """The streak after the evening of *day*: its vote closed *in_time*, or was extended.

        An evening changes it once: a run tried again after an outage, or a
        second vote closed by hand the same day, leaves it as it is.
        """
        if day == self.day:
            return self
        current = self.current + 1 if in_time else 0
        return VoteStreak(current=current, best=max(self.best, current), day=day)


def _opened(vote: Mapping[str, Any]) -> date | None:
    try:
        return date.fromisoformat(str(vote.get("date")))
    except ValueError:
        return None


def _evenings(opened: date, closed: date) -> int:
    """The evenings a vote took to close, those of the outage it went through left out."""
    evenings = (closed - opened).days
    first, last = OUTAGE
    if opened <= first and closed >= last:
        first = max(first, opened + timedelta(days=1))
        evenings = max(1, evenings - (last - first).days - 1)
    return evenings


def with_past_votes(
    vote_infos: Mapping[str, Any], votes: Iterable[Mapping[str, Any]]
) -> VoteStreak:
    """The server's streak and record, worked out from the votes held before it was counted.

    A vote doesn't say it was extended, but the next one opens when it closes:
    the evening after, it closed in time; later, the streak ended there. (Later
    can also mean the bot was down or the daily vote off: the streak is then
    shorter than it was. :data:`OUTAGE` is known, and not held against it.) A vote that never closed, its song gone,
    counts for nothing.
    """
    stored = VoteStreak.of(vote_infos)
    # The same day, the vote still open comes last.
    held = sorted(
        ((day, not vote.get("state"), vote) for vote in votes if (day := _opened(vote))),
        key=lambda one: one[:2],
    )
    current = best = 0
    for (day, unclosed, _), (following, _, _) in zip(held, held[1:], strict=False):
        evenings = _evenings(day, following)
        if evenings > 1:
            current = 0
        elif evenings == 1 and not unclosed:  # 0: closed by hand the day it opened
            current += 1
            best = max(best, current)
    counted_on = stored.day
    if held and str(held[-1][2].get("_id")) == str(vote_infos.get("track_id")):
        # The open vote: the evening it opened is the last one counted.
        counted_on = max(held[-1][0].isoformat(), stored.day or "")
        if vote_infos.get("extensions"):
            current = 0
    return VoteStreak(current=current, best=max(best, stored.best), day=counted_on)


def streak_line(streak: VoteStreak) -> str | None:
    """The line under a new vote, ``None`` while the streak is too short to show."""
    if streak.current < SHOWN_FROM:
        return None
    record = (
        f"Le record est à {streak.best}."
        if streak.best > streak.current
        else "On n'a jamais fait mieux."
    )
    return f"🔥 **{streak.current} votes d'affilée** sans prolongation. {record}"


def streak_over_line(before: VoteStreak, after: VoteStreak) -> str | None:
    """The line under a vote whose extension ended a streak that was shown."""
    if after.current or before.current < SHOWN_FROM:
        return None
    return f"💔 La série s'arrête à {before.current}. On repart de zéro, sans rancune."


def member_streak_line(votes: int) -> str | None:
    """The line of the private answer to a member's vote, ``None`` below :data:`SHOWN_FROM`."""
    if votes < SHOWN_FROM:
        return None
    return f"🔥 Ta série : **{votes} votes d'affilée**."
