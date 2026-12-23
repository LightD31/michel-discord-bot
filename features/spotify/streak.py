"""La série: how many daily votes in a row, for the server and for each member.

The server's streak grows when a vote closes
with :data:`~features.spotify.vote_reminder.MIN_VOTES` votes or more, holds while
a vote is extended but somebody voted on it (whoever voted on the first day did
their part), and ends the evening a vote has no vote at all. An evening with
nothing to close (every song voted on, the daily vote off, the song gone)
changes nothing.

Kept with the open poll, in ``vote_infos``.

A member's streak is the votes they took part in without missing one, counted
from the votes already stored (``SpotifyRepository.votes_in_a_row``) and shown to
them alone. A vote extended over several evenings is one vote: what the others
do never breaks it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from features.spotify.vote_reminder import MIN_VOTES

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

    def after(self, day: str, votes: int) -> VoteStreak:
        """The streak once the vote of the evening of *day* got *votes* votes.

        An evening changes it once: a run tried again after an outage, or a
        second vote closed by hand the same day, leaves it as it is.
        """
        if day == self.day or 0 < votes < MIN_VOTES:
            return self
        current = self.current + 1 if votes else 0
        return VoteStreak(current=current, best=max(self.best, current), day=day)


def streak_line(streak: VoteStreak) -> str | None:
    """The line under the open vote, ``None`` while the streak is too short to show."""
    if streak.current < SHOWN_FROM:
        return None
    record = (
        f"Le record est à {streak.best}."
        if streak.best > streak.current
        else "On n'a jamais fait mieux."
    )
    return f"🔥 **{streak.current} votes d'affilée** sans un soir vide. {record}"


def streak_over_line(before: VoteStreak, after: VoteStreak) -> str | None:
    """The line under a vote nobody voted on, when it ended a streak that was shown."""
    if after.current or before.current < SHOWN_FROM:
        return None
    return (
        f"💔 Personne n'a voté : la série s'arrête à {before.current}. "
        "On repart de zéro, sans rancune."
    )


def member_streak_line(votes: int) -> str | None:
    """The line of the private answer to a member's vote, ``None`` below :data:`SHOWN_FROM`."""
    if votes < SHOWN_FROM:
        return None
    return f"🔥 Ta série : **{votes} votes d'affilée**."
