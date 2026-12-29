"""Credit market analytics on stored observations (v0.5). Descriptive research only.

Conventions (see README "Credit market intelligence"):

* Changes are over a number of **observations** (1, 5, 21, 63), not calendar days; each reports its prior date.
* Every statistic states its sample: first and last date and observation count. A sample shorter than
  ``short_sample_years`` (ICE BofA series on FRED cover about 3 years) is flagged as not spanning a full credit
  cycle.
* Percentile = share of observations in the sample, up to and including the date, that are at or below the value
  (0–100). Z-score = (value − sample mean) / sample standard deviation. As-of versions use only observations dated on
  or before the as-of date, so retrospective statistics carry no look-ahead.
* Differentials use only dates on which both series have an observation (no filling); percent-quoted yields are
  differenced and expressed in basis points.
"""

from __future__ import annotations

import bisect
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from fixed_income_lab.config import Settings
from fixed_income_lab.market import credit_series as cs
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.storage import db

Point = tuple[date, Decimal]
HUNDRED = Decimal(100)
LAGS = (1, 5, 21, 63)
ROLLING = 63


# --------------------------------------------------------------------------------------------- loading

def load_points(conn: sqlite3.Connection, series_id: str) -> list[Point]:
    return [(date.fromisoformat(r[0]), Decimal(r[1])) for r in conn.execute(
        "SELECT observation_date, value FROM credit_observations WHERE series_id=? AND quality_status='observed' "
        "ORDER BY observation_date", (series_id,))]


def missing_count(conn: sqlite3.Connection, series_id: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM credit_observations WHERE series_id=? AND quality_status='missing'",
                        (series_id,)).fetchone()[0]


def revision_count(conn: sqlite3.Connection, series_id: str | None = None) -> int:
    if series_id:
        return conn.execute("SELECT COUNT(*) FROM credit_revisions WHERE series_id=?", (series_id,)).fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM credit_revisions").fetchone()[0]


def treasury_points(conn: sqlite3.Connection, series_id: str) -> list[Point]:
    """Official Treasury par yields (percent) from the existing store; observed values only."""
    return [(d, v) for d, v in db.observations_for(conn, series_id) if v is not None]


# ------------------------------------------------------------------------------------------ statistics

@dataclass(frozen=True)
class Change:
    lag: int
    prior_date: date
    prior_value: Decimal
    change: Decimal


def changes(points: list[Point], lags: tuple[int, ...] = LAGS) -> dict[int, Change | None]:
    out: dict[int, Change | None] = {}
    for lag in lags:
        if len(points) > lag:
            d0, v0 = points[-1 - lag]
            out[lag] = Change(lag, d0, v0, points[-1][1] - v0)
        else:
            out[lag] = None
    return out


def percentile_rank(sorted_values: list[Decimal], x: Decimal) -> Decimal:
    return Decimal(bisect.bisect_right(sorted_values, x)) * HUNDRED / Decimal(len(sorted_values))


def _mean_std(values: list[Decimal]) -> tuple[Decimal, Decimal | None]:
    n = len(values)
    mean = sum(values, Decimal(0)) / n
    if n < 2:
        return mean, None
    var = sum(((v - mean) ** 2 for v in values), Decimal(0)) / (n - 1)
    return mean, var.sqrt()


@dataclass(frozen=True)
class SampleStats:
    start: date
    end: date
    count: int
    years: Decimal
    mean: Decimal
    median: Decimal
    minimum: Decimal
    minimum_date: date
    maximum: Decimal
    maximum_date: date
    latest: Decimal
    latest_date: date
    percentile: Decimal
    zscore: Decimal | None
    rolling_mean: Decimal | None  # mean of the last ROLLING observations
    short_sample: bool

    @property
    def sample_label(self) -> str:
        return (f"{self.start} to {self.end}, {self.count:,} observations (~{self.years:.1f} years)"
                + ("; short sample, not a full credit cycle" if self.short_sample else ""))


def sample_stats(points: list[Point], short_years: Decimal = Decimal(10)) -> SampleStats | None:
    if len(points) < 2:
        return None
    values = [v for _, v in points]
    srt = sorted(values)
    n = len(srt)
    median = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2
    mean, std = _mean_std(values)
    lo_i = min(range(n), key=lambda i: (values[i], -i))  # most recent occurrence of the minimum
    hi_i = max(range(n), key=lambda i: (values[i], i))  # most recent occurrence of the maximum
    latest_d, latest = points[-1]
    years = Decimal((points[-1][0] - points[0][0]).days) / Decimal("365.25")
    roll = values[-ROLLING:]
    return SampleStats(points[0][0], latest_d, n, years, mean, median, values[lo_i], points[lo_i][0], values[hi_i],
                       points[hi_i][0], latest, latest_d, percentile_rank(srt, latest),
                       (latest - mean) / std if std else None,
                       sum(roll, Decimal(0)) / len(roll) if len(roll) == ROLLING else None, years < short_years)


def as_of(points: list[Point], d: date) -> list[Point]:
    """Only observations dated on or before `d` (no look-ahead)."""
    return points[:bisect.bisect_right([p[0] for p in points], d)]


def stats_as_of(points: list[Point], d: date, short_years: Decimal = Decimal(10)) -> SampleStats | None:
    return sample_stats(as_of(points, d), short_years)


def expanding_percentiles(points: list[Point], min_obs: int = 252) -> list[Point]:
    """Percentile of each observation within all observations up to and including it (no look-ahead)."""
    srt: list[Decimal] = []
    out: list[Point] = []
    for d, v in points:
        bisect.insort(srt, v)
        if len(srt) >= min_obs:
            out.append((d, percentile_rank(srt, v)))
    return out


def rolling_zscores(points: list[Point], window: int = 252) -> list[Point]:
    """Z-score of each observation against the trailing `window` observations including it (no look-ahead)."""
    q: deque[Decimal] = deque()
    s = ss = Decimal(0)
    out: list[Point] = []
    for d, v in points:
        q.append(v)
        s += v
        ss += v * v
        if len(q) > window:
            old = q.popleft()
            s -= old
            ss -= old * old
        if len(q) == window:
            n = Decimal(window)
            mean = s / n
            var = (ss - n * mean * mean) / (n - 1)
            if var > 0:
                out.append((d, (v - mean) / var.sqrt()))
    return out


def rolling_means(points: list[Point], window: int = ROLLING) -> list[Point]:
    q: deque[Decimal] = deque()
    s = Decimal(0)
    out: list[Point] = []
    for d, v in points:
        q.append(v)
        s += v
        if len(q) > window:
            s -= q.popleft()
        if len(q) == window:
            out.append((d, s / Decimal(window)))
    return out


def differential(a: list[Point], b: list[Point], scale: Decimal = Decimal(1)) -> list[Point]:
    """a − b on dates where both are observed, times `scale` (100 turns a percent difference into bps)."""
    bd = dict(b)
    return [(d, (v - bd[d]) * scale) for d, v in a if d in bd]


# --------------------------------------------------------------------------------------------- desk

@dataclass
class SeriesState:
    key: str
    label: str
    metric: str
    unit: str
    points: list[Point]
    freshness: fr.Freshness
    changes: dict[int, Change | None]
    stats: SampleStats | None
    spec: cs.CreditSeries | None = None  # None for differentials
    components: tuple[str, str] | None = None
    missing_rows: int = 0
    revisions: int = 0
    availability: str = "unverified"
    availability_detail: str = ""
    last_error: str = ""

    @property
    def latest(self) -> Point | None:
        return self.points[-1] if self.points else None

    @property
    def provider(self) -> str:
        return self.spec.provider if self.spec else "derived (same-date difference of stored series)"


@dataclass
class CreditDesk:
    today: date
    series: dict[str, SeriesState]
    differentials: dict[str, SeriesState]
    treasury: dict[str, list[Point]]
    short_years: Decimal
    stale_after: int

    def state(self, key: str) -> SeriesState | None:
        return self.series.get(key) or self.differentials.get(key)

    def by_metric(self, metric: str) -> list[SeriesState]:
        return [s for s in self.series.values() if s.metric == metric]


def _state(key: str, label: str, metric: str, unit: str, pts: list[Point], today: date, stale: int,
           short: Decimal, available: bool = True, **kw) -> SeriesState:
    return SeriesState(key, label, metric, unit, pts, fr.market_freshness(pts[-1][0] if pts else None, today, stale,
                                                                         available),
                       changes(pts), sample_stats(pts, short), **kw)


def build_credit_desk(conn: sqlite3.Connection, settings: Settings, today: date) -> CreditDesk:
    c = settings.credit
    meta = {r["series_id"]: r for r in conn.execute("SELECT * FROM credit_series")}
    runs = db.last_runs(conn)
    series: dict[str, SeriesState] = {}
    for spec in cs.CREDIT_SERIES:
        m = meta.get(spec.series_id)
        avail = m["availability"] if m else "unverified"
        series[spec.series_id] = _state(
            spec.series_id, spec.label, spec.metric, spec.canonical_unit, load_points(conn, spec.series_id), today,
            c.stale_after_business_days, c.short_sample_years, avail != "unavailable", spec=spec,
            missing_rows=missing_count(conn, spec.series_id), revisions=revision_count(conn, spec.series_id),
            availability=avail, availability_detail=(m["availability_detail"] or "") if m else "",
            last_error=(runs[spec.series_id]["error"] or "") if spec.series_id in runs
            and runs[spec.series_id]["status"] == "failed" else "")
    diffs: dict[str, SeriesState] = {}
    for key, label, a, b in cs.DIFFERENTIALS:
        sa, sb = series[a], series[b]
        scale = HUNDRED if sa.unit == "percent" else Decimal(1)
        pts = differential(sa.points, sb.points, scale)
        diffs[key] = _state(key, label, "differential", "bps", pts, today, c.stale_after_business_days,
                            c.short_sample_years, components=(a, b))
    treasury = {sid: treasury_points(conn, sid) for sid in ("TSY_2Y", "TSY_5Y", "TSY_7Y", "TSY_10Y")}
    return CreditDesk(today, series, diffs, treasury, c.short_sample_years, c.stale_after_business_days)


# ---------------------------------------------------------------------------------------- cycle periods

@dataclass(frozen=True)
class Period:
    key: str
    name: str
    start: date
    end: date | None  # None = through the latest observation


@dataclass(frozen=True)
class Episode:
    key: str
    label: str
    unit: str
    start_date: date
    start: Decimal
    peak_date: date
    peak: Decimal
    trough_date: date
    trough: Decimal
    end_date: date
    end: Decimal

    @property
    def widening(self) -> Decimal:
        return self.peak - self.start

    @property
    def compression(self) -> Decimal:
        return self.peak - self.end

    @property
    def net(self) -> Decimal:
        return self.end - self.start


COVERAGE_TOLERANCE_DAYS = 7


def episode(key: str, label: str, unit: str, points: list[Point], period: Period
            ) -> tuple[Episode | None, str]:
    """Start/peak/trough/end within the period, or (None, reason) when the series does not cover it."""
    if not points:
        return None, "no observations"
    if points[0][0] > period.start + timedelta(days=COVERAGE_TOLERANCE_DAYS):
        return None, f"series starts {points[0][0]} (after the period start; history not available)"
    end = period.end or points[-1][0]
    win = [p for p in points if period.start <= p[0] <= end]
    if len(win) < 2:
        return None, "fewer than two observations in the period"
    if end - win[-1][0] > timedelta(days=COVERAGE_TOLERANCE_DAYS):
        return None, f"series ends {win[-1][0]}, before the period end"
    pk = max(win, key=lambda p: p[1])
    tr = min(win, key=lambda p: p[1])
    return Episode(key, label, unit, win[0][0], win[0][1], pk[0], pk[1], tr[0], tr[1], win[-1][0], win[-1][1]), ""


def parse_periods(raw: list[dict]) -> list[Period]:
    out = []
    for r in raw:
        out.append(Period(str(r["key"]), str(r["name"]), date.fromisoformat(str(r["start"])),
                          date.fromisoformat(str(r["end"])) if r.get("end") else None))
    return out


CYCLE_SPREADS = ("BAMLC0A0CM", "BAMLH0A0HYM2", "BAMLC0A4CBBB", "BAMLH0A3HYC", "baa_minus_aaa_yield", "BAA10Y")
CYCLE_YIELDS = ("BAMLC0A0CMEY", "BAMLH0A0HYM2EY", "DBAA", "DAAA")
CYCLE_TREASURY = ("TSY_2Y", "TSY_10Y")
CYCLE_FUNDS = ("SHY", "IEF", "TLT", "AGG", "LQD", "HYG", "JNK")


@dataclass
class CycleResult:
    period: Period
    spreads: list[tuple[str, Episode | None, str]] = field(default_factory=list)
    yields: list[tuple[str, Episode | None, str]] = field(default_factory=list)
    treasury: list[tuple[str, Episode | None, str]] = field(default_factory=list)
    funds: list[tuple[str, object, str]] = field(default_factory=list)  # (ticker, RangeStats | None, reason)


def cycle(desk: CreditDesk, period: Period, fund_views: dict | None = None) -> CycleResult:
    from fixed_income_lab.research import fund_performance as fp

    res = CycleResult(period)
    for key in CYCLE_SPREADS:
        s = desk.state(key)
        ep, why = episode(key, s.label, s.unit, s.points, period)
        res.spreads.append((key, ep, why))
    for key in CYCLE_YIELDS:
        s = desk.state(key)
        ep, why = episode(key, s.label, s.unit, s.points, period)
        res.yields.append((key, ep, why))
    for sid in CYCLE_TREASURY:
        ep, why = episode(sid, f"{sid.replace('TSY_', '')} Treasury par yield (official)", "percent",
                          desk.treasury.get(sid, []), period)
        res.treasury.append((sid, ep, why))
    for t in CYCLE_FUNDS:
        v = (fund_views or {}).get(t)
        if v is None or v.series is None:
            res.funds.append((t, None, "no stored performance history"))
            continue
        end = period.end or v.series.last
        st = fp.range_stats(v.series, period.start, end)
        if st is None:
            why = (f"history starts {v.series.first_valid} (inception or data start), after the period start"
                   if period.start < v.series.first_valid else "not enough observations in the period")
            res.funds.append((t, None, why))
        else:
            res.funds.append((t, st, f"{v.series.kind_label}, {v.series.frequency}"))
    return res


# -------------------------------------------------------------------------------------- observations

@dataclass
class CreditObservation:
    kind: str
    subject: str
    title: str
    detail: str
    supporting: list[str]
    observation_dates: list[str]
    methodology: str
    window: str
    provenance: str
    limitations: str


def _bp(v: Decimal) -> str:
    return f"{v:+.0f} bps"


def _provenance(s: SeriesState) -> str:
    if s.spec:
        return f"FRED {s.spec.series_id} ({s.spec.provider}); {s.spec.source_url}"
    a, b = s.components or ("", "")
    return f"derived: FRED {a} minus FRED {b} on common dates"


def research_observations(desk: CreditDesk, settings: Settings, fund_views: dict | None = None
                          ) -> list[CreditObservation]:  # noqa: C901 - linear rule list
    c = settings.credit
    lag = c.change_lag_obs
    out: list[CreditObservation] = []
    lim_short = ("ICE BofA history on FRED covers about 3 years, so percentiles describe that window only, not a full "
                 "credit cycle. Wide spreads are not buying signals and narrow spreads are not selling signals.")

    def change_rule(key: str, threshold: Decimal, what: str) -> None:
        s = desk.state(key)
        if s is None or not s.points:
            return
        ch = s.changes.get(lag) if lag in s.changes else changes(s.points, (lag,))[lag]
        if ch is None or abs(ch.change) < threshold:
            return
        direction = "widened" if ch.change > 0 else "tightened"
        out.append(CreditObservation(
            "spread_change", key, f"{what} {direction} {_bp(ch.change)} over {lag} observations",
            f"{s.label}: {ch.prior_value:.0f} bps on {ch.prior_date} → {s.latest[1]:.0f} bps on {s.latest[0]}. "
            f"Threshold {threshold} bps.",
            [f"{s.label} {ch.prior_date}: {ch.prior_value} bps", f"{s.label} {s.latest[0]}: {s.latest[1]} bps"],
            [ch.prior_date.isoformat(), s.latest[0].isoformat()],
            f"latest value minus the value {lag} observations earlier (observation count, not calendar days)",
            f"{ch.prior_date} to {s.latest[0]}", _provenance(s),
            "Index-level spreads average many issuers; individual bonds and funds move differently."))

    change_rule("BAMLC0A0CM", c.ig_oas_change_bps, "Investment-grade OAS")
    change_rule("BAMLH0A0HYM2", c.hy_oas_change_bps, "High-yield OAS")
    change_rule("bbb_minus_aaa_oas", c.bbb_aaa_change_bps, "BBB − AAA OAS differential")
    change_rule("ccc_minus_bb_oas", c.ccc_bb_change_bps, "CCC − BB OAS differential")

    for key in ("BAMLC0A0CM", "BAMLH0A0HYM2", "bbb_minus_aaa_oas", "ccc_minus_bb_oas", "baa_minus_aaa_yield"):
        s = desk.state(key)
        if s is None or s.stats is None:
            continue
        st = s.stats
        if st.percentile >= c.percentile_high or st.percentile <= c.percentile_low:
            word = "wide" if st.percentile >= c.percentile_high else "narrow"
            out.append(CreditObservation(
                "relative_level", key, f"{s.label} is {word} relative to its available history "
                f"(percentile {st.percentile:.0f} of 100)",
                f"Latest {st.latest:.0f} bps on {st.latest_date}; sample {st.sample_label}; mean {st.mean:.0f}, "
                f"median {st.median:.0f}, range {st.minimum:.0f} ({st.minimum_date}) to {st.maximum:.0f} "
                f"({st.maximum_date})" + (f", z-score {st.zscore:+.2f}" if st.zscore is not None else "") + ".",
                [f"latest {st.latest} bps ({st.latest_date})", f"sample mean {st.mean:.2f}, median {st.median}"],
                [st.start.isoformat(), st.latest_date.isoformat()],
                "percentile = share of sample observations at or below the latest value; thresholds "
                f"{c.percentile_low}/{c.percentile_high}", st.sample_label, _provenance(s),
                lim_short if st.short_sample else "Wide or narrow relative to history is a hypothesis to investigate, "
                "not a signal; the sample's regime may differ from today's."))

    tsy = desk.treasury.get("TSY_10Y", [])
    for key, label in (("BAMLC0A0CMEY", "IG effective yield"), ("BAMLH0A0HYM2EY", "HY effective yield")):
        s = desk.state(key)
        if s is None or len(s.points) <= lag or len(tsy) <= lag:
            continue
        e1d, e1 = s.points[-1]
        e0d, e0 = s.points[-1 - lag]
        t1 = next((v for d, v in reversed(tsy) if d <= e1d), None)
        t0 = next((v for d, v in reversed(tsy) if d <= e0d), None)
        if t1 is None or t0 is None:
            continue
        gap = ((e1 - e0) - (t1 - t0)) * HUNDRED
        if abs(gap) >= c.divergence_bps:
            out.append(CreditObservation(
                "yield_divergence", key, f"{label} moved {gap:+.0f} bps relative to the 10Y Treasury over {lag} "
                "observations",
                f"{label} {e0}% ({e0d}) → {e1}% ({e1d}), change {(e1 - e0) * HUNDRED:+.0f} bps; 10Y Treasury par "
                f"yield {t0}% → {t1}%, change {(t1 - t0) * HUNDRED:+.0f} bps.",
                [f"{key} {e0d} {e0}%", f"{key} {e1d} {e1}%", f"TSY_10Y {t0}% → {t1}%"],
                [e0d.isoformat(), e1d.isoformat()],
                "change in index effective yield minus change in the official 10Y par yield (latest value on or "
                "before each date)", f"{e0d} to {e1d}", f"{_provenance(s)}; US Treasury TSY_10Y",
                "The index's duration differs from 10 years, so part of the gap is curve movement, not credit."))

    if fund_views:
        for t in ("LQD", "VCSH", "HYG", "JNK", "AGG"):
            v = fund_views.get(t)
            if v is None or v.series is None or v.drawdown is None:
                continue
            cur = v.drawdown.current_pct
            if cur <= -c.fund_drawdown_pct:
                out.append(CreditObservation(
                    "credit_fund_drawdown", t, f"{t} is {cur:.1f}% below its prior peak ({v.series.kind_label})",
                    f"Latest data {v.series.last}. Largest drawdown in the stored history: {v.drawdown.depth_pct:.1f}% "
                    f"({v.drawdown.peak_date} to {v.drawdown.trough_date}). Threshold {c.fund_drawdown_pct}%.",
                    [f"{t} series {v.series.label} to {v.series.last}"], [v.series.last.isoformat()],
                    "latest value of the fund's performance series relative to its running peak",
                    f"{v.series.points[0][0]} to {v.series.last}", v.series.source,
                    "Price-return series exclude distributions and overstate drawdowns."))

    for status in (fr.MISSING, fr.STALE):
        bad = [s for s in desk.series.values() if s.freshness.status == status]
        if not bad:
            continue
        failed = sorted({s.availability_detail for s in bad if s.availability_detail and status == fr.MISSING})
        out.append(CreditObservation(
            "data_quality", ", ".join(s.key for s in bad), f"{len(bad)} credit series {status}",
            ("No observations stored for: " if status == fr.MISSING else "No recent observation for: ")
            + ", ".join(f"{s.key}" + (f" (last fetch failed: {s.last_error})" if s.last_error else "") for s in bad)
            + ". The daily refresh retries every series; a series with no stored data is fetched in full.",
            [s.spec.source_url for s in bad if s.spec],
            [s.freshness.latest_observation_date.isoformat() for s in bad if s.freshness.latest_observation_date],
            f"business days since the latest observation (limit {desk.stale_after})", "latest observation",
            "FRED series pages listed in supporting" + (f"; availability: {'; '.join(failed)}" if failed else ""),

            "Stale or missing data are never filled from another source or another series."))
    return out


LIMITATIONS = (
    "ICE BofA spreads, effective yields and total-return indexes are available on FRED for only the latest ~3 years "
    "(since April 2026); the lab keeps what it has stored and accumulates history from here, but cannot reconstruct "
    "earlier ICE history. Long-run comparisons use Moody's Aaa/Baa yields (from 1983/1986), which are nominal yields "
    "on 20+-year bonds, not option-adjusted spreads.",
    "ICE BofA data are licensed for internal use only and Moody's data may not be redistributed: this research is "
    "for personal use and its data are not committed to the repository or shared.",
    "Option-adjusted spreads, nominal yield spreads, effective yields and total-return indexes are different metrics "
    "and are never substituted for one another.",
    "Percentiles and z-scores describe the stored sample only; a short sample is not a full credit cycle.",
    "Index-level spreads average many issuers; issuer-level credit, defaults and recoveries are not modeled.",
    "Observations are research hypotheses, not buy or sell signals.",
)


# --------------------------------------------------------------------------------------------- serialization

def _s(v: Decimal | None, places: int | None = None) -> str | None:
    if v is None:
        return None
    return str(v.quantize(Decimal(1).scaleb(-places))) if places is not None else str(v)


def stats_dict(st: SampleStats | None) -> dict | None:
    if st is None:
        return None
    return {"sample_start": st.start.isoformat(), "sample_end": st.end.isoformat(), "observation_count": st.count,
            "sample_years": _s(st.years, 2), "short_sample": st.short_sample, "mean": _s(st.mean, 4),
            "median": _s(st.median, 4), "minimum": _s(st.minimum), "minimum_date": st.minimum_date.isoformat(),
            "maximum": _s(st.maximum), "maximum_date": st.maximum_date.isoformat(),
            "latest_percentile": _s(st.percentile, 2), "latest_zscore": _s(st.zscore, 3),
            "rolling_mean_63_obs": _s(st.rolling_mean, 4)}


def state_dict(s: SeriesState) -> dict:
    spec = s.spec
    return {
        "id": s.key, "label": s.label, "metric": s.metric, "metric_label": cs.METRICS.get(s.metric, "differential"),
        "segment": spec.segment if spec else None,
        "segment_label": cs.SEGMENT_LABELS.get(spec.segment) if spec else None,
        "credit_grade": spec.grade if spec else None, "provider": s.provider, "unit": s.unit,
        "source_unit": spec.source_unit if spec else None,
        "unit_conversion": (f"source percent × {spec.to_canonical}" if spec and spec.canonical_unit == "bps"
                            else ("none" if spec else "same-date difference, in bps")),
        "frequency": spec.frequency if spec else "daily",
        "source_definition": spec.source_url if spec else f"FRED {s.components[0]} minus FRED {s.components[1]}",
        "licensing": spec.licensing if spec else "inherits the licensing of its components",
        "latest_value": _s(s.latest[1]) if s.latest else None,
        "latest_date": s.latest[0].isoformat() if s.latest else None,
        "changes": [{"observations": lag, "prior_date": c.prior_date.isoformat(), "prior_value": _s(c.prior_value),
                     "change": _s(c.change, 4)} if c else {"observations": lag, "prior_date": None,
                                                           "prior_value": None, "change": None}
                    for lag, c in s.changes.items()],
        "statistics": stats_dict(s.stats),
        "freshness": s.freshness.as_dict(), "availability": s.availability, "missing_rows": s.missing_rows,
        "revisions": s.revisions,
    }


def observation_dict(o: CreditObservation) -> dict:
    return {"kind": o.kind, "subject": o.subject, "title": o.title, "detail": o.detail, "supporting": o.supporting,
            "observation_dates": o.observation_dates, "methodology": o.methodology, "window": o.window,
            "provenance": o.provenance, "limitations": o.limitations}
