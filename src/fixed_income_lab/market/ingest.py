"""Backfill and incremental refresh of Treasury benchmark observations.

- Idempotent: re-ingesting identical data changes nothing; changed values become recorded revisions.
- Series that the source does not publish are marked `unavailable` (and retried on each backfill).
- Failures are recorded per series and never hide behind older data.
- Blank cells dated before a series' first published value are "not yet published", not missing
  observations, and are not stored (e.g. Treasury's 2-month column before 2018-10-16). Blanks after
  publication began are stored as missing.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Protocol

from fixed_income_lab.market.series import ALL_SERIES, SeriesSpec
from fixed_income_lab.sources.base import FetchResult, SeriesUnavailable, SourceError
from fixed_income_lab.storage import db


class SourceClient(Protocol):
    source: str
    transport: str

    def fetch(self, series_id: str, start: date | None = None) -> FetchResult: ...


@dataclass
class SeriesOutcome:
    series_id: str
    status: str  # success | failed | unavailable | skipped
    received: int = 0
    inserted: int = 0
    revised: int = 0
    latest: date | None = None
    error: str | None = None


@dataclass
class IngestSummary:
    run_type: str
    transport: str
    source: str = ""
    outcomes: list[SeriesOutcome] = field(default_factory=list)

    @property
    def new_rows(self) -> int:
        return sum(o.inserted for o in self.outcomes)

    @property
    def failures(self) -> list[SeriesOutcome]:
        return [o for o in self.outcomes if o.status == "failed"]


def _latest_stored(conn: sqlite3.Connection, spec: SeriesSpec) -> date | None:
    row = conn.execute(
        "SELECT MAX(observation_date) FROM observations WHERE source=? AND series_id=?",
        (spec.source, spec.series_id),
    ).fetchone()
    return date.fromisoformat(row[0]) if row and row[0] else None


def _availability(conn: sqlite3.Connection, spec: SeriesSpec) -> str:
    row = conn.execute("SELECT availability FROM series WHERE source=? AND series_id=?",
                       (spec.source, spec.series_id)).fetchone()
    return row[0] if row else "unverified"


def _has_observed(conn: sqlite3.Connection, spec: SeriesSpec) -> bool:
    return conn.execute("SELECT 1 FROM observations WHERE source=? AND series_id=? AND quality_status='observed' "
                        "LIMIT 1", (spec.source, spec.series_id)).fetchone() is not None


def ingest(conn: sqlite3.Connection, client: SourceClient, run_type: str, *, start: date | None = None,
           lookback_days: int = 14, specs: tuple[SeriesSpec, ...] | None = None) -> IngestSummary:
    """run_type 'backfill': fetch from `start` (None = full history) for every series of the client's source.
    run_type 'refresh': fetch from (latest stored - lookback) for series not known to be unavailable;
    a series with no stored data is backfilled in full. The client paces its own requests."""
    if specs is None:
        specs = tuple(s for s in ALL_SERIES if s.source == client.source)
    summary = IngestSummary(run_type, client.transport, client.source)
    for spec in specs:
        if run_type == "refresh" and _availability(conn, spec) == "unavailable":
            summary.outcomes.append(SeriesOutcome(spec.series_id, "skipped",
                                                  error="marked unavailable at last backfill"))
            continue
        fetch_start = start
        if run_type == "refresh":
            latest = _latest_stored(conn, spec)
            fetch_start = latest - timedelta(days=lookback_days) if latest else start
        started = db.utcnow()
        outcome = SeriesOutcome(spec.series_id, "failed")
        ref = None
        try:
            result = client.fetch(spec.series_id, fetch_start)
            ref = result.source_reference
            rows = result.observations
            if not _has_observed(conn, spec):
                first = next((i for i, o in enumerate(rows) if o.value is not None), len(rows))
                rows = rows[first:]
            inserted, revised = db.upsert_observations(
                conn, spec, ((o.observation_date, o.value) for o in rows), ref, started)
            observed = [o.observation_date for o in result.observations if o.value is not None]
            outcome = SeriesOutcome(spec.series_id, "success", len(rows), inserted, revised,
                                    max(observed) if observed else None)
            db.set_availability(conn, spec, "available", f"verified via {result.transport}", started)
        except SeriesUnavailable as exc:
            outcome = SeriesOutcome(spec.series_id, "unavailable", error=str(exc))
            db.set_availability(conn, spec, "unavailable", str(exc), started)
        except SourceError as exc:
            outcome = SeriesOutcome(spec.series_id, "failed", error=str(exc))
        db.record_run(
            conn, run_type=run_type, source=spec.source, series_id=spec.series_id, transport=client.transport,
            started_at=db.iso(started), finished_at=db.iso(db.utcnow()), status=outcome.status,
            rows_received=outcome.received, rows_inserted=outcome.inserted, rows_revised=outcome.revised,
            latest_observation_date=outcome.latest.isoformat() if outcome.latest else None,
            request_reference=ref, error=outcome.error,
        )
        conn.commit()
        summary.outcomes.append(outcome)
    return summary
