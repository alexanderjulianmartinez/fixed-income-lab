"""Business-day-aware freshness rules.

Business days exclude weekends, US federal holidays (H.15 does not publish Treasury yields on
them, e.g. Columbus Day, Veterans Day) and NYSE holidays (e.g. Good Friday).

A market series is `current` when at most N business days have fully elapsed after its latest
observation, counting days strictly between the observation date and today (today is still in
progress). A normal FRED publication lag of one business day is therefore current.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import holidays

CURRENT = "current"
STALE = "stale"
MISSING = "missing"  # configured and published, but no observations stored
UNAVAILABLE = "unavailable"  # the source does not publish this series


@lru_cache(maxsize=64)
def _holidays_for(year: int) -> frozenset[date]:
    fed = holidays.US(years=year)
    nyse = holidays.financial_holidays("NYSE", years=year)
    return frozenset(set(fed.keys()) | set(nyse.keys()))


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in _holidays_for(d.year)


def business_days_between(start: date, end: date) -> int:
    """Business days strictly after `start` and strictly before `end`."""
    count = 0
    d = start + timedelta(days=1)
    while d < end:
        if is_business_day(d):
            count += 1
        d += timedelta(days=1)
    return count


def today_in(tz: str, now: datetime | None = None) -> date:
    now = now or datetime.now(ZoneInfo(tz))
    return now.astimezone(ZoneInfo(tz)).date()


@dataclass(frozen=True)
class Freshness:
    status: str
    latest_observation_date: date | None
    business_days_elapsed: int | None
    detail: str

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "latest_observation_date": self.latest_observation_date.isoformat()
            if self.latest_observation_date else None,
            "business_days_elapsed": self.business_days_elapsed,
            "detail": self.detail,
        }


def market_freshness(latest: date | None, today: date, stale_after: int, available: bool = True) -> Freshness:
    if not available:
        return Freshness(UNAVAILABLE, None, None, "source does not publish this series")
    if latest is None:
        return Freshness(MISSING, None, None, "no observations stored")
    elapsed = business_days_between(latest, today)
    if elapsed <= stale_after:
        return Freshness(CURRENT, latest, elapsed,
                         f"{elapsed} business day(s) without a newer observation (limit {stale_after})")
    return Freshness(STALE, latest, elapsed,
                     f"{elapsed} business days without a newer observation (limit {stale_after})")


def cash_freshness(observation_date: date, today: date, stale_after_days: int) -> Freshness:
    age = (today - observation_date).days
    status = CURRENT if age <= stale_after_days else STALE
    return Freshness(status, observation_date, None,
                     f"manual rate entered for {observation_date.isoformat()} ({age} day(s) old, "
                     f"limit {stale_after_days})")
