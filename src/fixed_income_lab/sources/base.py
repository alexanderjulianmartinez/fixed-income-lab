"""Types shared by source adapters."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from fixed_income_lab import __version__

USER_AGENT = f"fixed-income-lab/{__version__} (+https://github.com/alexanderjulianmartinez/fixed-income-lab)"


class SourceError(Exception):
    """A request failed or returned something that is not the expected observation data."""


class SeriesUnavailable(SourceError):
    """The source does not publish this series."""


@dataclass(frozen=True)
class RawObservation:
    observation_date: date
    value: Decimal | None  # None = source published the date without a value
    raw_value: str


@dataclass(frozen=True)
class FetchResult:
    series_id: str
    observations: list[RawObservation]
    source_reference: str  # request URL with any API key removed
    transport: str


def parse_value(raw: str) -> Decimal | None:
    text = (raw or "").strip()
    if text in ("", ".", "N/A"):
        return None
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise SourceError(f"unparseable value {raw!r}") from exc


class Pacer:
    """Sleeps between network requests to respect source request limits."""

    def __init__(self, pause_seconds: float):
        self.pause_seconds = pause_seconds
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None and self.pause_seconds:
            remaining = self.pause_seconds - (time.monotonic() - self._last)
            if remaining > 0:
                time.sleep(remaining)
        self._last = time.monotonic()
