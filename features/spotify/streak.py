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

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: The streak is shown from this many votes on: before that, it isn't one yet.
SHOWN_FROM = 3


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
