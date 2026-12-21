"""The daily backup runs at its hour, even when the timer wakes a moment early."""

import asyncio
from datetime import UTC, datetime

import pytest

from extensions import backup
from src.core import clock

BACKUP_HOUR = 4


def _run_at(monkeypatch, moment: datetime) -> int:
    """Fire the hourly task at *moment*; how many backups it made."""
    calls = []

    async def backup_all(**kwargs):
        calls.append(kwargs)
        return "data/backups/test"

    monkeypatch.setattr(clock, "now", lambda: moment)
    monkeypatch.setattr(clock, "local_now", lambda: clock.to_local(moment))
    monkeypatch.setattr(backup.mongo_manager, "backup_all", backup_all)
    monkeypatch.setattr(backup, "_load_backup_config", lambda: {"backupHour": BACKUP_HOUR})
    extension = object.__new__(backup.BackupExtension)
    asyncio.run(backup.BackupExtension.daily_backup.callback(extension))
    return len(calls)


@pytest.mark.parametrize(
    ("moment", "backups"),
    [
        # Paris is UTC+1 in December. 21 December 2026: the run that was skipped.
        (datetime(2026, 12, 21, 2, 59, 59, 999000, tzinfo=UTC), 1),
        (datetime(2026, 12, 21, 3, 0, 0, 2000, tzinfo=UTC), 1),
        (datetime(2026, 12, 21, 3, 0, 2, 612000, tzinfo=UTC), 1),
        # The runs of the hours around it, early or not.
        (datetime(2026, 12, 21, 2, 0, 0, 3000, tzinfo=UTC), 0),
        (datetime(2026, 12, 21, 3, 59, 59, 999000, tzinfo=UTC), 0),
        (datetime(2026, 12, 21, 4, 0, 0, 3000, tzinfo=UTC), 0),
    ],
)
def test_the_daily_backup_runs_once_at_its_hour(monkeypatch, moment, backups):
    assert _run_at(monkeypatch, moment) == backups


def test_an_early_wake_up_before_the_spring_change_names_the_hour_after_it(monkeypatch):
    # 29 March 2026: 01:59:59.999 is followed by 03:00 in Paris.
    moment = datetime(2026, 3, 29, 0, 59, 59, 999000, tzinfo=UTC)
    monkeypatch.setattr(clock, "now", lambda: moment)
    assert clock.scheduled_hour() == 3
