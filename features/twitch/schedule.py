"""A streamer's Twitch schedule as the planning embed shows it: which segments, and their text.

The extension fetches the schedule (``twitchAPI``) and builds the embed; the
choice of segments and each field's text are here, tested with segments built
in the test (``tests/test_twitch_schedule.py``). A segment is anything with
``title``, ``category`` (with a ``name``), ``start_time`` and ``end_time``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from src.core import clock
from src.core.text import format_discord_timestamp

# The server's "LIVE" emoji, in three parts.
LIVE_EMOJI = (
    "<:live_1:1265285043891343391><:live_2:1265285055186468864><:live_3:1265285063818477703>"
)
# Segments further away are left out of the planning.
HORIZON = timedelta(days=10)
# Closer than this, a segment says "in 3 hours" rather than its date.
SOON = timedelta(days=2)


def _bounds(segment: Any) -> tuple[datetime, datetime]:
    start = clock.as_utc(segment.start_time)
    end = clock.as_utc(segment.end_time) if segment.end_time is not None else start
    return start, end


def planned(segments: list[Any], now: datetime) -> list[tuple[Any, bool]]:
    """The segments to show, each with whether it is on now; those past the horizon left out."""
    out = []
    for segment in segments:
        start, end = _bounds(segment)
        if start < now < end:
            out.append((segment, True))
        elif start < now + HORIZON:
            out.append((segment, False))
    return out


def segment_field(segment: Any, now: datetime, *, live: bool) -> tuple[str, str]:
    """A segment as an embed field: its title, then its category and when."""
    start, end = _bounds(segment)
    title = segment.title if segment.title is not None else "Pas de titre défini"
    category = segment.category.name if segment.category is not None else "Pas de catégorie définie"
    hours = f"({format_discord_timestamp(start, 't')}-{format_discord_timestamp(end, 't')})"
    if live:
        return f"{LIVE_EMOJI} {title}", f"**{category}\nEn cours {hours}\n​**"
    when = format_discord_timestamp(start, "R" if start < now + SOON else "D")
    return title, f"{category}\n{when} {hours}\n​"


__all__ = ["HORIZON", "LIVE_EMOJI", "SOON", "planned", "segment_field"]
