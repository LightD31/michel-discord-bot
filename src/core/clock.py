"""The bot's clock: instants in UTC, wall times in the community's time zone.

Every instant the bot keeps (a deadline, a creation date) is a timezone-aware
UTC ``datetime``; MongoDB returns them that way too (``tz_aware`` client in
:mod:`src.core.db`). Wall times are what members type and what daily
schedules mean ("20:00", "every day at 9"): they are read in :data:`LOCAL_TZ`
and turned into UTC instants with :func:`at_local`. Calendar steps (the next
day, week or month of a recurring reminder) are taken in local time too, so
a 20:00 reminder stays at 20:00 across a daylight saving change.

``tests/test_datetimes.py`` refuses naive ``datetime.now()`` / ``utcnow()``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

# The time zone of the community: hours members type, daily schedules, and
# dates shown as text. The ``tzdata`` package ships the database, so it works
# on an image without /usr/share/zoneinfo.
LOCAL_TZ = ZoneInfo("Europe/Paris")


# Day and month names, independent of the process locale.
WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTH_NAMES = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)


def now() -> datetime:
    """The current instant, in UTC."""
    return datetime.now(UTC)


def local_now() -> datetime:
    """The current instant, on the community's wall clock."""
    return datetime.now(LOCAL_TZ)


def fired_for() -> datetime:
    """The instant an on-the-hour task was fired for, to compare with a deadline.

    A timer can wake a moment before its time: a run due at 04:00 has started
    at 03:59:59.999, when ``now()`` still reads 3 o'clock and what is due at 4 waits
    an hour more. Half a minute of margin falls after the hour that was meant.
    """
    return now() + timedelta(seconds=30)


def scheduled_hour() -> int:
    """The wall-clock hour an on-the-hour task was fired for (:func:`fired_for`)."""
    return to_local(fired_for()).hour


def to_local(moment: datetime) -> datetime:
    """*moment* on the community's wall clock (a naive one is taken as UTC)."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(LOCAL_TZ)


def as_utc(moment: datetime) -> datetime:
    """*moment* in UTC (a naive one is taken as UTC already)."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def at_local(day: date, hour: int = 0, minute: int = 0) -> datetime:
    """The UTC instant of *day* at *hour*:*minute* on the community's wall clock.

    A wall time skipped by the spring change (02:30 that night) lands on the
    same moment an hour later; one repeated by the autumn change is its first
    occurrence.
    """
    # fold=0: a skipped time is read with the offset before the change, so it
    # converts to the instant one gap later; a repeated one is its first pass.
    return datetime.combine(day, time(hour, minute), tzinfo=LOCAL_TZ).astimezone(UTC)


def local_step(moment: datetime, step: timedelta) -> datetime:
    """*moment* plus *step* of wall-clock time, as a UTC instant (``+1 day`` keeps 20:00)."""
    wall = to_local(moment).replace(tzinfo=None) + step
    return wall.replace(tzinfo=LOCAL_TZ).astimezone(UTC)


def next_at_local(hour: int, minute: int) -> datetime:
    """The next time the wall clock reads *hour*:*minute*: today, or tomorrow once past."""
    today = local_now().date()
    moment = at_local(today, hour, minute)
    if moment <= now():
        moment = at_local(today + timedelta(days=1), hour, minute)
    return moment


def french_date(day: date) -> str:
    """``samedi 10 octobre 2026``."""
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTH_NAMES[day.month - 1]} {day.year}"


__all__ = [
    "LOCAL_TZ",
    "MONTH_NAMES",
    "WEEKDAYS",
    "french_date",
    "as_utc",
    "at_local",
    "local_now",
    "local_step",
    "next_at_local",
    "now",
    "fired_for",
    "scheduled_hour",
    "to_local",
]
