"""Benchmark levels, changes, curve spreads, breakeven inflation proxies and source selection.

Each benchmark (category + maturity) may have one series per source (US Treasury official, FRED).
Observations are never merged across sources. For current reporting the *preferred* series of a
benchmark is the official Treasury series unless FRED has a strictly more recent observation (e.g. the
Treasury request failed); ties go to Treasury. The choice and every alternate are exposed.

All derived values use aligned observation dates from a single source: a spread exists only on dates
where both legs were observed in the same source. Changes compare observations of the same series (or
the same aligned spread).

Units: yields in percent; yield changes and curve spreads in basis points; breakeven proxies in
percent (nominal minus real par yield). Breakeven proxies are NOT inflation forecasts: they also embed
inflation risk and liquidity premia.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from fixed_income_lab.decimals import BPS_PER_PERCENT
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.series import (
    ALL_SERIES,
    FRED,
    SOURCE_PREFERENCE,
    US_TREASURY,
    SeriesSpec,
    get,
    series_for,
)
from fixed_income_lab.storage import db

Points = list[tuple[date, Decimal]]

MONTH_LOOKBACK_DAYS = 30
MONTH_TOLERANCE_DAYS = 7
SELECTION_RULE = ("official US Treasury series unless FRED has a strictly more recent observation; "
                  "ties go to US Treasury")


@dataclass(frozen=True)
class DerivedSpec:
    benchmark_id: str
    label: str
    long_leg: str  # benchmark id
    short_leg: str  # benchmark id
    kind: str  # curve_spread | breakeven_proxy
    unit: str  # basis_points | percent

    @property
    def methodology(self) -> str:
        legs = f"{self.long_leg} − {self.short_leg}"
        if self.kind == "curve_spread":
            return f"({legs}) × 100 on dates where both are observed in the same source; par yields"
        return (f"{legs} (nominal minus real par yield) on dates where both are observed in the same source; a "
                "market-implied breakeven proxy that includes inflation risk and liquidity premia, not an "
                "inflation forecast")


DERIVED: tuple[DerivedSpec, ...] = (
    DerivedSpec("us_treasury_10y_2y_spread", "10Y − 2Y spread", "us_treasury_10y", "us_treasury_2y",
                "curve_spread", "basis_points"),
    DerivedSpec("us_treasury_10y_3m_spread", "10Y − 3M spread", "us_treasury_10y", "us_treasury_3m",
                "curve_spread", "basis_points"),
    DerivedSpec("us_breakeven_proxy_5y", "5Y breakeven proxy", "us_treasury_5y", "us_treasury_real_5y",
                "breakeven_proxy", "percent"),
    DerivedSpec("us_breakeven_proxy_10y", "10Y breakeven proxy", "us_treasury_10y", "us_treasury_real_10y",
                "breakeven_proxy", "percent"),
)


def aligned_difference(a: Points, b: Points, scale: Decimal = Decimal(1)) -> Points:
    """(a - b) * scale on dates present in both inputs only."""
    b_map = dict(b)
    return [(d, (v - b_map[d]) * scale) for d, v in a if d in b_map]


@dataclass(frozen=True)
class Change:
    window: str  # "1_observation" | "5_observations" | "approx_1_month"
    value_bps: Decimal | None
    reference_date: date | None
    reference_value: Decimal | None


def compute_changes(points: Points, value_scale: Decimal = BPS_PER_PERCENT) -> dict[str, Change]:
    """Changes of the latest point vs earlier observations, in basis points.

    value_scale converts the series' unit to bps (100 for percent series, 1 for bps series).
    """
    if not points:
        return {w: Change(w, None, None, None) for w in ("1_observation", "5_observations", "approx_1_month")}
    latest_date, latest = points[-1]

    def mk(window: str, ref: tuple[date, Decimal] | None) -> Change:
        if ref is None:
            return Change(window, None, None, None)
        return Change(window, (latest - ref[1]) * value_scale, ref[0], ref[1])

    out = {
        "1_observation": mk("1_observation", points[-2] if len(points) >= 2 else None),
        "5_observations": mk("5_observations", points[-6] if len(points) >= 6 else None),
    }
    target = latest_date - timedelta(days=MONTH_LOOKBACK_DAYS)
    ref = None
    for d, v in reversed(points):
        if d <= target:
            if (target - d).days <= MONTH_TOLERANCE_DAYS:
                ref = (d, v)
            break
    out["approx_1_month"] = mk("approx_1_month", ref)
    return out


@dataclass(frozen=True)
class BenchmarkState:
    spec: SeriesSpec
    value: Decimal | None
    observation_date: date | None
    freshness: fr.Freshness
    changes: dict[str, Change]
    source_reference: str | None
    ingested_at: str | None

    @property
    def source(self) -> str:
        return self.spec.source


@dataclass(frozen=True)
class DerivedState:
    spec: DerivedSpec
    source: str
    value: Decimal | None
    observation_date: date | None
    inputs: dict[str, Decimal]  # benchmark id -> value on observation_date (same source)
    input_series: dict[str, str]  # benchmark id -> source series id
    changes: dict[str, Change]
    freshness: fr.Freshness


@dataclass
class MarketSnapshot:
    today: date
    series: dict[str, BenchmarkState]  # every source series, by series id
    benchmarks: dict[str, BenchmarkState]  # preferred series per benchmark id
    derived: dict[str, DerivedState]  # preferred source per derived id
    derived_by_source: dict[tuple[str, str], DerivedState]
    series_points: dict[str, Points]
    alternates: dict[str, list[BenchmarkState]] = field(default_factory=dict)

    def value(self, benchmark_id: str) -> Decimal | None:
        b = self.benchmarks.get(benchmark_id)
        return b.value if b else None


def choose(states: list[BenchmarkState]) -> BenchmarkState:
    """Pick the preferred state from states ordered by SOURCE_PREFERENCE."""
    dated = [s.observation_date for s in states if s.observation_date]
    if not dated:
        return next((s for s in states if s.freshness.status != fr.UNAVAILABLE), states[0])
    latest = max(dated)
    return next(s for s in states if s.observation_date == latest)


def _state(conn: sqlite3.Connection, spec: SeriesSpec, pts: Points, today: date, stale_after: int,
           available: bool) -> BenchmarkState:
    meta = None
    if pts:
        meta = conn.execute(
            "SELECT source_reference, ingested_at FROM observations WHERE series_id=? AND observation_date=?",
            (spec.series_id, pts[-1][0].isoformat())).fetchone()
    return BenchmarkState(
        spec=spec,
        value=pts[-1][1] if pts else None,
        observation_date=pts[-1][0] if pts else None,
        freshness=fr.market_freshness(pts[-1][0] if pts else None, today, stale_after, available),
        changes=compute_changes(pts),
        source_reference=meta["source_reference"] if meta else None,
        ingested_at=meta["ingested_at"] if meta else None,
    )


def build_snapshot(conn: sqlite3.Connection, today: date, stale_after: int,
                   specs: tuple[SeriesSpec, ...] = ALL_SERIES) -> MarketSnapshot:
    availability = {r["series_id"]: r["availability"] for r in db.series_rows(conn)}
    points: dict[str, Points] = {}
    series: dict[str, BenchmarkState] = {}
    for spec in specs:
        pts: Points = [(d, v) for d, v in db.observations_for(conn, spec.series_id) if v is not None]
        points[spec.series_id] = pts
        series[spec.series_id] = _state(conn, spec, pts, today, stale_after,
                                        availability.get(spec.series_id) != "unavailable")

    by_benchmark: dict[str, list[BenchmarkState]] = {}
    for st in series.values():
        by_benchmark.setdefault(st.spec.benchmark_id, []).append(st)
    benchmarks: dict[str, BenchmarkState] = {}
    alternates: dict[str, list[BenchmarkState]] = {}
    for bid, states in by_benchmark.items():
        states.sort(key=lambda s: SOURCE_PREFERENCE.index(s.source))
        benchmarks[bid] = choose(states)
        alternates[bid] = [s for s in states if s is not benchmarks[bid]]

    derived_by_source: dict[tuple[str, str], DerivedState] = {}
    derived: dict[str, DerivedState] = {}
    for d in DERIVED:
        scale = BPS_PER_PERCENT if d.unit == "basis_points" else Decimal(1)
        candidates = []
        for source in SOURCE_PREFERENCE:
            long_spec, short_spec = series_for(d.long_leg, source), series_for(d.short_leg, source)
            if long_spec is None or short_spec is None or long_spec.series_id not in points:
                continue
            a, b = points[long_spec.series_id], points.get(short_spec.series_id, [])
            aligned = aligned_difference(a, b, scale)
            latest = aligned[-1] if aligned else None
            state = DerivedState(
                spec=d, source=source,
                value=latest[1] if latest else None,
                observation_date=latest[0] if latest else None,
                inputs={d.long_leg: dict(a)[latest[0]], d.short_leg: dict(b)[latest[0]]} if latest else {},
                input_series={d.long_leg: long_spec.series_id, d.short_leg: short_spec.series_id},
                changes=compute_changes(aligned, Decimal(1) if d.unit == "basis_points" else BPS_PER_PERCENT),
                freshness=fr.market_freshness(latest[0] if latest else None, today, stale_after),
            )
            derived_by_source[(d.benchmark_id, source)] = state
            points[f"{d.benchmark_id}:{source}"] = aligned
            candidates.append(state)
        dated = [c.observation_date for c in candidates if c.observation_date]
        chosen = next((c for c in candidates if c.observation_date == max(dated)), None) if dated else (
            candidates[0] if candidates else None)
        if chosen:
            derived[d.benchmark_id] = chosen
            points[d.benchmark_id] = points[f"{d.benchmark_id}:{chosen.source}"]
    return MarketSnapshot(today, series, benchmarks, derived, derived_by_source, points, alternates)


@dataclass(frozen=True)
class Discrepancy:
    benchmark_id: str
    observation_date: date
    treasury_value: Decimal
    fred_value: Decimal

    @property
    def diff_bps(self) -> Decimal:
        return (self.treasury_value - self.fred_value) * BPS_PER_PERCENT


@dataclass
class SourceComparison:
    overlapping_observations: int
    differing_observations: int
    max_abs_diff_bps: Decimal | None
    recent_differences: list[Discrepancy]
    treasury_only_recent: list[tuple[str, date]]  # last 10 business days: Treasury observed, FRED has nothing yet
    window_days: int


def compare_sources(conn: sqlite3.Connection, today: date, recent_limit: int = 20,
                    window_days: int = 14) -> SourceComparison:
    """Compare overlapping Treasury vs FRED observations (same category, maturity and date)."""
    base = """FROM observations t JOIN observations f
                ON f.source = ? AND t.source = ? AND f.category = t.category
               AND f.maturity_months = t.maturity_months AND f.observation_date = t.observation_date
             WHERE t.quality_status = 'observed' AND f.quality_status = 'observed'"""
    args = (FRED, US_TREASURY)
    overlap, = conn.execute(f"SELECT COUNT(*) {base}", args).fetchone()
    rows = conn.execute(
        f"""SELECT t.series_id, t.observation_date, t.value AS tv, f.value AS fv {base}
              AND CAST(t.value AS REAL) != CAST(f.value AS REAL)
            ORDER BY t.observation_date DESC""", args).fetchall()
    diffs = []
    for r in rows:
        tv, fv = Decimal(r["tv"]), Decimal(r["fv"])
        if tv != fv:
            diffs.append(Discrepancy(get(r["series_id"]).benchmark_id, date.fromisoformat(r["observation_date"]),
                                     tv, fv))
    since = (today - timedelta(days=window_days)).isoformat()
    only = conn.execute(
        """SELECT t.series_id, t.observation_date FROM observations t
           WHERE t.source = ? AND t.quality_status = 'observed' AND t.observation_date >= ?
             AND EXISTS (SELECT 1 FROM series s WHERE s.source = ? AND s.category = t.category
                         AND s.maturity_months = t.maturity_months AND s.availability = 'available')
             AND NOT EXISTS (SELECT 1 FROM observations f WHERE f.source = ? AND f.category = t.category
                             AND f.maturity_months = t.maturity_months AND f.observation_date = t.observation_date)
           ORDER BY t.observation_date DESC, t.series_id""", (US_TREASURY, since, FRED, FRED)).fetchall()
    return SourceComparison(
        overlapping_observations=overlap,
        differing_observations=len(diffs),
        max_abs_diff_bps=max((abs(d.diff_bps) for d in diffs), default=None),
        recent_differences=diffs[:recent_limit],
        treasury_only_recent=[(get(r[0]).benchmark_id, date.fromisoformat(r[1])) for r in only],
        window_days=window_days,
    )
