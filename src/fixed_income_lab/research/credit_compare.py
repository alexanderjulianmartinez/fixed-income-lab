"""Credit versus Treasury fund comparisons (v0.5): composes the fund desk, the aligned comparison and the combined
scenario model. The pairs are not matched: durations, holdings and conventions differ, and the differences are
stated rather than hidden. A difference between two funds' SEC yields is not an option-adjusted spread.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from fixed_income_lab.research import credit_scenarios as csn
from fixed_income_lab.research import fund_research as frs

PAIRS: tuple[tuple[str, str], ...] = (("IEF", "LQD"), ("SHY", "HYG"), ("SHY", "JNK"))
RATE_ONLY = csn.Scenario("rate_up_100", "+100 bps government yields", Decimal(100), Decimal(0), Decimal(0))
SPREAD_ONLY = csn.Scenario("spread_up_100", "+100 bps credit spreads", Decimal(0), Decimal(100), Decimal(100))


@dataclass
class PairView:
    treasury: frs.FundView
    credit: frs.FundView
    comparison: frs.Comparison
    rate_effects: dict[str, csn.FundEffect]
    spread_effects: dict[str, csn.FundEffect]
    duration_gap: Decimal | None
    sec_yield_gap_bps: Decimal | None
    notes: list[str]


def pair_view(desk: frs.FundDesk, treasury: str, credit: str) -> PairView | None:
    t, c = desk.views.get(treasury), desk.views.get(credit)
    if t is None or c is None:
        return None
    comp = frs.compare(desk, [treasury, credit])
    rate = {e.ticker: e for e in csn.fund_effects(desk.views, RATE_ONLY, (treasury, credit))}
    spread = {e.ticker: e for e in csn.fund_effects(desk.views, SPREAD_ONLY, (treasury, credit))}
    gap = (Decimal(c.duration.value) - Decimal(t.duration.value)) if t.duration and c.duration else None
    ygap = ((Decimal(c.yield_obs.value) - Decimal(t.yield_obs.value)) * 100
            if t.yield_obs and c.yield_obs and t.yield_obs.field == c.yield_obs.field else None)
    notes = []
    if gap is not None and abs(gap) >= Decimal("0.5"):
        notes.append(f"Duration mismatch: {credit} {c.duration.value} y vs {treasury} {t.duration.value} y "
                     f"({gap:+.2f} y), so part of any return or yield difference is interest-rate exposure, "
                     "not credit.")
    if c.below_ig_pct is not None:
        notes.append(f"{credit} holds {c.below_ig_pct:.1f}% below investment grade or not rated (issuer breakdown).")
    if ygap is not None:
        notes.append(f"Published 30-day SEC yield difference {ygap:+.0f} bps: credit, duration, structure and expenses "
                     "combined. It is not an option-adjusted spread.")
    if comp.aligned is None:
        notes.append("No overlapping performance history.")
    elif any(s.kind == "price_return" for s in comp.series):
        notes.append("One fund's history is price return only (distributions excluded): returns are not "
                     "like-for-like.")
    return PairView(t, c, comp, rate, spread, gap, ygap, notes)


def pairs(desk: frs.FundDesk, wanted: tuple[tuple[str, str], ...] = PAIRS) -> list[PairView]:
    return [p for p in (pair_view(desk, a, b) for a, b in wanted) if p is not None]
