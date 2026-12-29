"""Historical fund performance: total return vs price return, trailing periods, volatility, drawdowns, alignment.

Conventions:

* A **total-return index** includes distributions (reinvested). A **price** series (NAV or market close) does not.
  The two are never mixed: distributions are added only to an unadjusted price series (``total_return_index``),
  never to an index that already includes them.
* ``total_return_index`` reinvests each distribution at the price of its ex-date:
  ``TR_t = TR_{t-1} × (P_t + D_t) / P_{t-1}``, where ``D_t`` is the total distribution per share going ex on t.
  A distribution whose ex-date has no price is applied at the next priced date (and reported).
* Period return = V(end) / V(start) − 1 with V(d) = the last value on or before d. A period is evaluated only when
  the series (and the fund) existed on its start date: no pre-inception performance is ever produced.
* Trailing periods end at the series' last date. Months are shifted month-end-aware (a month-end anchor maps to the
  target month's end). 3- and 5-year returns are annualized as (1 + R)^(1/n) − 1, custom ranges as
  (1 + R)^(365.25/days) − 1, and ranges shorter than one year are not annualized.
* Volatility = sample standard deviation of periodic simple returns × √(periods per year): 252 for daily data,
  12 for month-end data. Month-end data understate intra-month swings and drawdowns.
* Maximum drawdown = the deepest fall of the series below its running peak, with peak, trough and recovery dates.
* A one-day move larger than ``DISCONTINUITY`` in a price series is treated as an unexplained discontinuity (for
  example an unadjusted share split): price-return analysis starts after the last one unless split factors are
  configured.
"""

from __future__ import annotations

import bisect
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from fixed_income_lab.research.funds import DistributionRow

Point = tuple[date, Decimal]
ONE = Decimal(1)
HUNDRED = Decimal(100)
DISCONTINUITY = Decimal("0.25")
PERIODS_PER_YEAR = {"daily": 252, "monthly": 12}
Kind = Literal["total_return", "price_return", "modeled_total_return"]


@dataclass(frozen=True)
class Series:
    key: str
    label: str
    kind: Kind
    frequency: Literal["daily", "monthly"]
    points: tuple[Point, ...]
    source: str
    note: str = ""
    inception: date | None = None  # periods may not start before this date
    warnings: tuple[str, ...] = ()

    @property
    def first_valid(self) -> date:
        first = self.points[0][0]
        return max(first, self.inception) if self.inception else first

    @property
    def last(self) -> date:
        return self.points[-1][0]

    @property
    def kind_label(self) -> str:
        return {"total_return": "total return (observed)", "price_return": "price return only (observed)",
                "modeled_total_return": "modeled total return"}[self.kind]


def infer_frequency(points: list[Point] | tuple[Point, ...]) -> Literal["daily", "monthly"]:
    if len(points) < 3:
        return "monthly"
    gaps = sorted((b[0] - a[0]).days for a, b in zip(points, points[1:], strict=False))
    return "daily" if gaps[len(gaps) // 2] <= 7 else "monthly"


def make_series(key: str, label: str, kind: Kind, points: list[Point], source: str, note: str = "",
                inception: date | None = None, warnings: tuple[str, ...] = ()) -> Series | None:
    pts = tuple(sorted(points))
    if len(pts) < 2:
        return None
    return Series(key, label, kind, infer_frequency(pts), pts, source, note, inception, warnings)


# --------------------------------------------------------------------------------------------- construction

def total_return_index(prices: list[Point], dists: list[DistributionRow], base: Decimal = Decimal(10000)
                       ) -> tuple[list[Point], list[str]]:
    """Total-return index from an UNADJUSTED price series and per-share distributions (reinvested at ex-date)."""
    if len(prices) < 2:
        return [], ["fewer than two prices"]
    dates = [d for d, _ in prices]
    pending: dict[date, Decimal] = {}
    notes: list[str] = []
    for d in dists:
        if d.ex_date < dates[0] or d.ex_date > dates[-1]:
            continue
        i = bisect.bisect_left(dates, d.ex_date)
        if dates[i] != d.ex_date:
            notes.append(f"distribution ex {d.ex_date} has no price; applied on {dates[i]}")
        pending[dates[i]] = pending.get(dates[i], Decimal(0)) + d.total
    out = [(dates[0], base)]
    for (_, p0), (d1, p1) in zip(prices, prices[1:], strict=False):
        out.append((d1, out[-1][1] * (p1 + pending.get(d1, Decimal(0))) / p0))
    if pending.get(dates[0]):
        notes.append(f"distribution on the first date {dates[0]} is not reflected (no prior price)")
    return out, notes


def discontinuities(points: list[Point] | tuple[Point, ...], threshold: Decimal = DISCONTINUITY
                    ) -> list[tuple[date, Decimal]]:
    return [(b[0], b[1] / a[1] - ONE) for a, b in zip(points, points[1:], strict=False)
            if abs(b[1] / a[1] - ONE) > threshold]


def apply_splits(points: list[Point], splits: list[tuple[date, Decimal]]) -> list[Point]:
    """Adjust prices before each split date by the split ratio (new shares per old share)."""
    out = []
    for d, v in points:
        factor = ONE
        for sd, ratio in splits:
            if d < sd:
                factor *= ratio
        out.append((d, v / factor))
    return out


# ------------------------------------------------------------------------------------------------- returns

def _eom(d: date) -> bool:
    return d.day == monthrange(d.year, d.month)[1]


def shift_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = monthrange(y, m)[1]
    return date(y, m, last if _eom(d) else min(d.day, last))


def value_on_or_before(points: tuple[Point, ...] | list[Point], d: date) -> Point | None:
    i = bisect.bisect_right([p[0] for p in points], d)
    return points[i - 1] if i else None


def annualize(total: Decimal, years: Decimal) -> Decimal:
    if years <= 0:
        raise ValueError("years must be positive")
    return (ONE + total) ** (ONE / years) - ONE


@dataclass(frozen=True)
class PeriodReturn:
    key: str
    label: str
    start: date
    end: date
    total_pct: Decimal | None
    annualized_pct: Decimal | None
    status: str  # ok | insufficient_history
    note: str = ""


def period_return(s: Series, start: date, end: date) -> tuple[Decimal | None, Point | None, Point | None, str]:
    if start < s.first_valid:
        why = (f"fund inception {s.inception}" if s.inception and start < s.inception
               else f"history starts {s.points[0][0]}")
        return None, None, None, f"insufficient history ({why})"
    a, b = value_on_or_before(s.points, start), value_on_or_before(s.points, end)
    if a is None or b is None or b[0] <= a[0]:
        return None, a, b, "insufficient history"
    return b[1] / a[1] - ONE, a, b, ""


PERIODS = (("1m", "1 month", 1, None), ("3m", "3 months", 3, None), ("ytd", "Year to date", None, None),
           ("1y", "1 year", 12, None), ("3y", "3 years (annualized)", 36, 3), ("5y", "5 years (annualized)", 60, 5))


def trailing_returns(s: Series, as_of: date | None = None) -> list[PeriodReturn]:
    end = as_of or s.last
    end_pt = value_on_or_before(s.points, end)
    if end_pt is None:
        return []
    end = end_pt[0]
    out = []
    for key, label, months, years in PERIODS:
        start = date(end.year - 1, 12, 31) if key == "ytd" else shift_months(end, -months)
        total, _, _, why = period_return(s, start, end)
        ann = None
        if total is not None and years:
            ann = annualize(total, Decimal(years)) * HUNDRED
        out.append(PeriodReturn(key, label, start, end, None if total is None else total * HUNDRED, ann,
                                "ok" if total is not None else "insufficient_history", why))
    return out


def periodic_returns(points: tuple[Point, ...] | list[Point], since: date | None = None) -> list[Decimal]:
    return [b[1] / a[1] - ONE for a, b in zip(points, points[1:], strict=False) if since is None or a[0] >= since]


def volatility(points: tuple[Point, ...] | list[Point], frequency: str, since: date | None = None) -> Decimal | None:
    """Annualized volatility in percent (sample standard deviation × √periods per year)."""
    rets = periodic_returns(points, since)
    if len(rets) < 3:
        return None
    mean = sum(rets, Decimal(0)) / len(rets)
    var = sum(((r - mean) ** 2 for r in rets), Decimal(0)) / (len(rets) - 1)
    return var.sqrt() * Decimal(PERIODS_PER_YEAR[frequency]).sqrt() * HUNDRED


@dataclass(frozen=True)
class Drawdown:
    depth_pct: Decimal  # <= 0
    peak_date: date
    trough_date: date
    recovery_date: date | None  # first date back at or above the prior peak; None = not recovered
    current_pct: Decimal  # latest value vs running peak


def max_drawdown(points: tuple[Point, ...] | list[Point]) -> Drawdown | None:
    if len(points) < 2:
        return None
    peak_v, peak_d = points[0][1], points[0][0]
    worst, w_peak, w_trough = Decimal(0), points[0][0], points[0][0]
    for d, v in points:
        if v > peak_v:
            peak_v, peak_d = v, d
        dd = v / peak_v - ONE
        if dd < worst:
            worst, w_peak, w_trough = dd, peak_d, d
    recovery = None
    if worst < 0:
        target = next(v for d, v in points if d == w_peak)
        recovery = next((d for d, v in points if d > w_trough and v >= target), None)
    return Drawdown(worst * HUNDRED, w_peak, w_trough, recovery, (points[-1][1] / peak_v - ONE) * HUNDRED)


def drawdown_curve(points: tuple[Point, ...] | list[Point]) -> list[Point]:
    out, peak = [], None
    for d, v in points:
        peak = v if peak is None or v > peak else peak
        out.append((d, (v / peak - ONE) * HUNDRED))
    return out


# ------------------------------------------------------------------------------------- windows and alignment

def window(s: Series, start: date | None, end: date | None) -> tuple[Point, ...]:
    """Points from the value on or before `start` (the base) through `end`."""
    pts = s.points
    if start is not None:
        base = value_on_or_before(pts, start)
        pts = tuple(p for p in pts if p[0] > start)
        if base is not None:
            pts = (base,) + pts
    if end is not None:
        pts = tuple(p for p in pts if p[0] <= end)
    return pts


@dataclass(frozen=True)
class RangeStats:
    key: str
    start: date
    end: date
    total_pct: Decimal
    annualized_pct: Decimal | None
    volatility_pct: Decimal | None
    drawdown: Drawdown | None


def range_stats(s: Series, start: date, end: date) -> RangeStats | None:
    if start < s.first_valid:
        return None
    pts = window(s, start, end)
    if len(pts) < 2:
        return None
    total = pts[-1][1] / pts[0][1] - ONE
    days = (pts[-1][0] - pts[0][0]).days
    ann = annualize(total, Decimal(days) / Decimal("365.25")) * HUNDRED if days >= 365 else None
    return RangeStats(s.key, pts[0][0], pts[-1][0], total * HUNDRED, ann, volatility(pts, s.frequency),
                      max_drawdown(pts))


def to_month_end(points: tuple[Point, ...] | list[Point]) -> list[Point]:
    """The last observation of each calendar month (only months with data)."""
    out: dict[tuple[int, int], Point] = {}
    for d, v in points:
        out[(d.year, d.month)] = (d, v)
    return [out[k] for k in sorted(out)]


@dataclass
class Aligned:
    start: date
    end: date
    frequency: str
    dates: list[date]
    growth: dict[str, list[Decimal]] = field(default_factory=dict)  # rebased to 10,000 on `start`
    excluded: dict[str, str] = field(default_factory=dict)


def align(series: list[Series], start: date | None = None, end: date | None = None,
          base: Decimal = Decimal(10000)) -> Aligned | None:
    """Common-period growth of `base`: overlapping window, coarsest frequency, shared dates only."""
    usable = [s for s in series if s is not None]
    if not usable:
        return None
    lo = max(s.first_valid for s in usable)
    hi = min(s.last for s in usable)
    if start is not None:
        lo = max(lo, start)
    if end is not None:
        hi = min(hi, end)
    if hi <= lo:
        return None
    monthly = any(s.frequency == "monthly" for s in usable)
    keyed: dict[str, dict] = {}
    for s in usable:
        pts = window(s, lo, hi)
        if monthly:
            pts = tuple(to_month_end(pts))
            keyed[s.key] = {(d.year, d.month): (d, v) for d, v in pts}
        else:
            keyed[s.key] = {d: (d, v) for d, v in pts}
    common = sorted(set.intersection(*(set(k) for k in keyed.values())))
    if len(common) < 2:
        return None
    dates = [date(k[0], k[1], monthrange(k[0], k[1])[1]) if monthly else k for k in common]
    if monthly:  # an incomplete final month is labelled with its last shared observation, never a future date
        dates[-1] = min(dates[-1], max(min(m[common[-1]][0] for m in keyed.values()), dates[-2]))
    out = Aligned(dates[0], dates[-1], "monthly" if monthly else "daily", dates)
    for key, m in keyed.items():
        first = m[common[0]][1]
        out.growth[key] = [m[k][1] / first * base for k in common]
    return out
