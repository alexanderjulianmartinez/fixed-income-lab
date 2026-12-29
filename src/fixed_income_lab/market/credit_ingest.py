"""Backfill and incremental refresh of credit market series from FRED (reuses the FRED adapter).

* Values are validated against plausibility bounds in the source unit, then converted to the canonical unit
  (OAS and yield spreads: percent × 100 = basis points; yields: percent; total-return indexes: points). The source
  value is stored alongside, so every conversion can be checked.
* Idempotent: identical values change nothing; a changed value is recorded in ``credit_revisions`` first.
* Missing rows (blank in FRED's CSV) are stored as missing, never zero. Blank rows before a series' first
  published value are not stored.
* FRED keeps only a rolling 3-year window of ICE BofA history. Rows that leave FRED's window are kept here (the
  observations table rejects DELETE); a refresh only touches the dates FRED returns.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from decimal import Decimal

from fixed_income_lab.market.credit_series import CREDIT_SERIES, SOURCE_BOUNDS, CreditSeries
from fixed_income_lab.market.ingest import IngestSummary, SeriesOutcome, SourceClient
from fixed_income_lab.sources.base import SeriesUnavailable, SourceError
from fixed_income_lab.storage import db


def register(conn: sqlite3.Connection, specs: Iterable[CreditSeries] = CREDIT_SERIES) -> None:
    for s in specs:
        conn.execute(
            """INSERT INTO credit_series (series_id, source, provider, label, metric, segment, grade, source_unit,
                   canonical_unit, frequency, source_url, licensing) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (series_id) DO UPDATE SET source=excluded.source, provider=excluded.provider,
                   label=excluded.label, metric=excluded.metric, segment=excluded.segment, grade=excluded.grade,
                   source_unit=excluded.source_unit, canonical_unit=excluded.canonical_unit,
                   frequency=excluded.frequency, source_url=excluded.source_url, licensing=excluded.licensing""",
            (s.series_id, s.source, s.provider, s.label, s.metric, s.segment, s.grade, s.source_unit,
             s.canonical_unit, s.frequency, s.source_url, s.licensing))
    conn.commit()


def to_canonical(spec: CreditSeries, source_value: Decimal | None) -> Decimal | None:
    """Validate a source-unit value and convert it to the canonical unit (exact Decimal arithmetic)."""
    if source_value is None:
        return None
    lo, hi = SOURCE_BOUNDS[spec.metric]
    if not lo <= source_value <= hi:
        raise SourceError(f"{spec.series_id}: value {source_value} {spec.source_unit} outside the plausible range "
                          f"[{lo}, {hi}] for {spec.metric}; unit or series changed?")
    return source_value * spec.to_canonical


def _fmt(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")


def upsert(conn: sqlite3.Connection, spec: CreditSeries, rows: Iterable[tuple[date, Decimal | None]],
           source_reference: str, at: datetime) -> tuple[int, int]:
    """Rows are (date, SOURCE-unit value). Returns (inserted, revised). Every row is validated before any is written,
    so an implausible value rejects the whole batch."""
    inserted = revised = 0
    stamp = db.iso(at)
    prepared = [(d, src, to_canonical(spec, src)) for d, src in rows]
    for d, src, canon in prepared:
        new_v, new_src = _fmt(canon), _fmt(src)
        status = "missing" if new_v is None else "observed"
        cur = conn.execute("SELECT value, source_value FROM credit_observations WHERE series_id=? AND "
                           "observation_date=?", (spec.series_id, d.isoformat())).fetchone()
        if cur is None:
            conn.execute(
                """INSERT INTO credit_observations (series_id, observation_date, value, canonical_unit, source_value,
                       source_unit, quality_status, source_reference, ingested_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                (spec.series_id, d.isoformat(), new_v, spec.canonical_unit, new_src, spec.source_unit, status,
                 source_reference, stamp))
            inserted += 1
        elif not _same(cur["value"], new_v):
            conn.execute(
                """INSERT INTO credit_revisions (series_id, observation_date, old_value, new_value, old_source_value,
                       new_source_value, source_reference, revised_at) VALUES (?,?,?,?,?,?,?,?)""",
                (spec.series_id, d.isoformat(), cur["value"], new_v, cur["source_value"], new_src, source_reference,
                 stamp))
            conn.execute(
                """UPDATE credit_observations SET value=?, source_value=?, quality_status=?, source_reference=?,
                       revised_at=? WHERE series_id=? AND observation_date=?""",
                (new_v, new_src, status, source_reference, stamp, spec.series_id, d.isoformat()))
            revised += 1
    return inserted, revised


def _same(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    return Decimal(a) == Decimal(b)


def _latest(conn: sqlite3.Connection, series_id: str) -> date | None:
    r = conn.execute("SELECT MAX(observation_date) FROM credit_observations WHERE series_id=?", (series_id,)).fetchone()
    return date.fromisoformat(r[0]) if r and r[0] else None


def _first_observed(conn: sqlite3.Connection, series_id: str) -> date | None:
    r = conn.execute("SELECT MIN(observation_date) FROM credit_observations WHERE series_id=? AND "
                     "quality_status='observed'", (series_id,)).fetchone()
    return date.fromisoformat(r[0]) if r and r[0] else None


def _set_availability(conn: sqlite3.Connection, series_id: str, availability: str, detail: str, at: datetime):
    conn.execute("UPDATE credit_series SET availability=?, availability_detail=?, availability_checked_at=? "
                 "WHERE series_id=?", (availability, detail, db.iso(at), series_id))


def ingest(conn: sqlite3.Connection, client: SourceClient, run_type: str = "refresh", *,
           specs: Iterable[CreditSeries] = CREDIT_SERIES, lookback_days: int = 14) -> IngestSummary:
    """'backfill': everything FRED serves. 'refresh': from (latest stored − lookback); unknown series in full."""
    register(conn, specs)
    summary = IngestSummary(run_type, client.transport, "FRED (credit)")
    for spec in specs:
        latest = _latest(conn, spec.series_id)
        start = latest - timedelta(days=lookback_days) if run_type == "refresh" and latest else None
        started = db.utcnow()
        ref = None
        try:
            result = client.fetch(spec.series_id, start)
            ref = result.source_reference
            rows = result.observations
            first_obs = _first_observed(conn, spec.series_id)
            if first_obs is None:
                first = next((i for i, o in enumerate(rows) if o.value is not None), len(rows))
                rows = rows[first:]
            else:  # blanks before the first published value are not observations of anything
                rows = [o for o in rows if o.value is not None or o.observation_date > first_obs]
            ins, rev = upsert(conn, spec, ((o.observation_date, o.value) for o in rows), ref, started)
            seen = [o.observation_date for o in rows if o.value is not None]
            outcome = SeriesOutcome(spec.series_id, "success", len(rows), ins, rev, max(seen) if seen else None)
            _set_availability(conn, spec.series_id, "available", f"verified via {result.transport}", started)
        except SeriesUnavailable as exc:
            outcome = SeriesOutcome(spec.series_id, "unavailable", error=str(exc))
            _set_availability(conn, spec.series_id, "unavailable", str(exc), started)
        except SourceError as exc:
            outcome = SeriesOutcome(spec.series_id, "failed", error=str(exc))
        db.record_run(conn, run_type=f"credit_{run_type}", source="FRED", series_id=spec.series_id,
                      transport=client.transport, started_at=db.iso(started), finished_at=db.iso(db.utcnow()),
                      status=outcome.status, rows_received=outcome.received, rows_inserted=outcome.inserted,
                      rows_revised=outcome.revised,
                      latest_observation_date=outcome.latest.isoformat() if outcome.latest else None,
                      request_reference=ref, error=outcome.error)
        conn.commit()
        summary.outcomes.append(outcome)
    return summary
