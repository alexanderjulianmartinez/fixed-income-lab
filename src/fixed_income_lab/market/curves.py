"""Nominal and real Treasury yield curves from a single source on a single observation date.

A curve is resolved to the latest date on or before the requested date on which its source's anchor
(10-year) series was observed. Each point is taken from that exact date and source only; a maturity
without an observation on that date is a gap (None), never interpolated or borrowed from another date
or source.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from fixed_income_lab.market.series import ALL_SERIES, NOMINAL, REAL, SOURCE_PREFERENCE, SeriesSpec

ANCHOR_MATURITY = 120


def specs(category: str, source: str) -> list[SeriesSpec]:
    return sorted((s for s in ALL_SERIES if s.category == category and s.source == source),
                  key=lambda s: s.maturity_months)


def anchor(category: str, source: str) -> SeriesSpec:
    return next(s for s in specs(category, source) if s.maturity_months == ANCHOR_MATURITY)


@dataclass(frozen=True)
class CurvePoint:
    spec: SeriesSpec
    value: Decimal | None


@dataclass(frozen=True)
class Curve:
    category: str
    source: str
    requested_date: date | None
    curve_date: date | None
    points: list[CurvePoint]

    @property
    def observed(self) -> list[CurvePoint]:
        return [p for p in self.points if p.value is not None]


def resolve_curve_date(conn: sqlite3.Connection, category: str, source: str, requested: date | None) -> date | None:
    sql = "SELECT MAX(observation_date) FROM observations WHERE series_id=? AND quality_status='observed'"
    args: list = [anchor(category, source).series_id]
    if requested:
        sql += " AND observation_date<=?"
        args.append(requested.isoformat())
    row = conn.execute(sql, args).fetchone()
    return date.fromisoformat(row[0]) if row and row[0] else None


def curve_on(conn: sqlite3.Connection, category: str, requested: date | None = None,
             source: str | None = None) -> Curve:
    """Curve for one source. With source=None, use the preferred source: the official Treasury curve unless
    FRED's anchor has a strictly more recent observation (ties go to Treasury)."""
    if source is None:
        source = preferred_curve_source(conn, category)
    curve_date = resolve_curve_date(conn, category, source, requested)
    values: dict[str, Decimal] = {}
    if curve_date:
        for r in conn.execute(
            """SELECT series_id, value FROM observations
               WHERE category=? AND source=? AND observation_date=? AND quality_status='observed'""",
            (category, source, curve_date.isoformat()),
        ):
            values[r["series_id"]] = Decimal(r["value"])
    points = [CurvePoint(s, values.get(s.series_id)) for s in specs(category, source)]
    return Curve(category, source, requested, curve_date, points)


def preferred_curve_source(conn: sqlite3.Connection, category: str) -> str:
    latest = {src: resolve_curve_date(conn, category, src, None) for src in SOURCE_PREFERENCE}
    dated = [d for d in latest.values() if d]
    if not dated:
        return SOURCE_PREFERENCE[0]
    return next(src for src in SOURCE_PREFERENCE if latest[src] == max(dated))


def one_month_before(d: date) -> date:
    return d - timedelta(days=30)


__all__ = ["NOMINAL", "REAL", "Curve", "CurvePoint", "curve_on", "one_month_before", "preferred_curve_source"]
