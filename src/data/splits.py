"""Chronological evaluation periods and the archived-forecast availability rule.

All boundaries are UTC. No shuffling: every training hour precedes its
validation or test hours by at least EMBARGO_HOURS.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _utc(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, tzinfo=timezone.utc)


# Forecast lead columns are complete from 2024-01-21 12:00 UTC.
TRAIN_START = _utc(2024, 1, 22)
# Retrospective test: already inspected, but no model selection on it.
TEST_START = _utc(2026, 1, 1)
# Conservative spacing between periods. The planned horizon is 1-24 h; this
# does not handle publication delays (use per-feature availability for that).
EMBARGO_HOURS = 72
# Rolling-origin validation: each quarter of 2025, trained on all before it.
VALIDATION_FOLDS = tuple(
    (name, _utc(2025, first, 1), _utc(2025 + (first == 10), (first + 2) % 12 + 1, 1))
    for name, first in (("2025Q1", 1), ("2025Q2", 4), ("2025Q3", 7), ("2025Q4", 10))
)

# Margin over the GFS delay seen in Open-Meteo metadata (5.4 to 6.5 h).
GFS_PUBLICATION_DELAY_HOURS = 7


def is_development(moment: datetime) -> bool:
    """True for hours that exploratory and model-selection work may use."""
    return moment < TEST_START


def fold_ranges(start: datetime, end: datetime) -> tuple[tuple[datetime, datetime], ...]:
    """(train_start, train_end) and (start, end); ends are exclusive."""
    return ((TRAIN_START, start - timedelta(hours=EMBARGO_HOURS)), (start, end))


def previous_day_run(valid: datetime, lead_day: int) -> datetime:
    """Model run behind previous_dayN, as observed for gfs_seamless.

    The run is the last 6-hourly cycle at or before valid - 24*N hours, so the
    real lead is 24*N + (valid hour mod 6).
    """
    moment = valid - timedelta(hours=24 * lead_day)
    return moment.replace(hour=moment.hour - moment.hour % 6, minute=0, second=0, microsecond=0)


def is_available(
    issue_time: datetime,
    valid: datetime,
    lead_day: int,
    delay_hours: float = GFS_PUBLICATION_DELAY_HOURS,
) -> bool:
    """Could previous_dayN for `valid` have been read at `issue_time`?"""
    if lead_day < 1:
        return False  # day 0 is the latest run; never a historical feature
    published = previous_day_run(valid, lead_day) + timedelta(hours=delay_hours)
    return published <= issue_time


def usable_lead_day(issue_time: datetime, horizon_hours: int) -> int:
    """Freshest previous_dayN that was published at issue_time."""
    valid = issue_time + timedelta(hours=horizon_hours)
    lead_day = 1
    while not is_available(issue_time, valid, lead_day):
        lead_day += 1
    return lead_day
