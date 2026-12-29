"""Descriptive research observations from simple configurable thresholds.

These describe what changed in stored data. They are not validated trading signals and never
recommend buying or selling anything.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from fixed_income_lab.config import Settings
from fixed_income_lab.decimals import to_str
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import MarketSnapshot
from fixed_income_lab.research.cash import CashDesk


@dataclass
class ResearchObservation:
    check_id: str
    title: str
    triggered: bool
    evaluated: bool
    detected_at: str
    metric_value: str | None
    metric_unit: str
    threshold: str
    supporting_observations: list[dict] = field(default_factory=list)
    methodology: str = ""
    data_freshness: list[dict] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    not_evaluated_reason: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


DESCRIPTIVE = "Descriptive research observation from stored data; not a trading signal or a recommendation."


def evaluate(snapshot: MarketSnapshot, desk: CashDesk, settings: Settings,
             detected_at: str) -> list[ResearchObservation]:
    out: list[ResearchObservation] = []

    # 1. Treasury after-tax yield advantage over each fresh, comparable cash product.
    thr = settings.treasury_after_tax_advantage_bps
    primary = desk.primary_benchmark
    eligible = [p for p in desk.products if p.eligible and p.advantage_vs_primary_bps is not None]
    # (unconfirmed, stale, non-comparable and acceptance-test entries are never eligible)
    base = dict(
        metric_unit="basis_points",
        threshold=f">= {to_str(thr)} bps",
        methodology=("after_tax = comparable_annual_yield x (1 - effective_tax_rate); advantage = "
                     "(Treasury benchmark after-tax - product after-tax) x 100. Treasury benchmark converted from "
                     "bond-equivalent CMT to an effective annual estimate."),
        assumptions=[f"Tax profile: {desk.tax_profile.label} [{desk.tax_profile.status}]",
                     f"Capital: ${to_str(desk.capital_usd, 2)}",
                     "Direct Treasury interest: federal + NIIT taxable, state/local exempt"],
        limitations=["Benchmark CMT yield is not an executable quote; actual bill yields, fees and holding "
                     "period differ.", "Savings/MMF rates are variable and manually recorded.",
                     "Simplified marginal-rate model; not tax advice.", DESCRIPTIVE],
        detected_at=detected_at,
    )
    if primary is None or primary.after_tax_yield is None or not primary.eligible:
        out.append(ResearchObservation("treasury_after_tax_advantage", "Treasury after-tax advantage vs cash",
                                       False, False, metric_value=None,
                                       not_evaluated_reason="primary Treasury benchmark missing or not current",
                                       **base))
    elif not eligible:
        out.append(ResearchObservation("treasury_after_tax_advantage", "Treasury after-tax advantage vs cash",
                                       False, False, metric_value=None,
                                       not_evaluated_reason="no current, comparable manual cash observations",
                                       **base))
    for p in eligible:
        adv = -p.advantage_vs_primary_bps
        out.append(ResearchObservation(
            f"treasury_after_tax_advantage:{p.observation_id}",
            f"{primary.name} vs {p.provider} {p.name}: after-tax advantage",
            triggered=adv >= thr, evaluated=True, metric_value=to_str(adv, 3),
            supporting_observations=[
                {"name": primary.name, "source": primary.source, "series": primary.series_id,
                 "published_yield_pct": to_str(primary.published_yield),
                 "comparable_yield_pct": to_str(primary.comparable.value, 4),
                 "after_tax_yield_pct": to_str(primary.after_tax_yield, 4),
                 "observation_date": str(primary.observation_date)},
                {"name": f"{p.provider} {p.name}", "published_yield_pct": to_str(p.published_yield),
                 "yield_convention": p.yield_convention, "comparable_yield_pct": to_str(p.comparable.value, 4),
                 "after_tax_yield_pct": to_str(p.after_tax_yield, 4), "observation_date": str(p.observation_date),
                 "caveats": p.caveats},
            ],
            data_freshness=[primary.freshness.as_dict(), p.freshness.as_dict()],
            **base,
        ))

    # 2. Curve spread change over five aligned observations.
    thr = settings.curve_spread_change_5obs_bps
    for key in ("us_treasury_10y_2y_spread", "us_treasury_10y_3m_spread"):
        d = snapshot.derived[key]
        ch = d.changes["5_observations"]
        common = dict(
            metric_unit="basis_points", threshold=f"|change| >= {to_str(thr)} bps", detected_at=detected_at,
            methodology=f"{d.spec.methodology} (source: {d.source}); change = latest aligned spread - spread 5 "
                        "aligned observations earlier",
            data_freshness=[d.freshness.as_dict()],
            assumptions=["Five observations = five dates on which both legs were observed"],
            limitations=["CMT benchmarks are interpolated by Treasury", DESCRIPTIVE],
        )
        if ch.value_bps is None:
            out.append(ResearchObservation(key + ":5obs", f"{d.spec.label} 5-observation change", False, False,
                                           metric_value=None, not_evaluated_reason="insufficient aligned history",
                                           **common))
            continue
        out.append(ResearchObservation(
            key + ":5obs", f"{d.spec.label} 5-observation change", abs(ch.value_bps) >= thr, True,
            metric_value=to_str(ch.value_bps, 2),
            supporting_observations=[
                {"date": str(d.observation_date), "spread_bps": to_str(d.value, 2),
                 "inputs_pct": {k: to_str(v) for k, v in d.inputs.items()}},
                {"date": str(ch.reference_date), "spread_bps": to_str(ch.reference_value, 2)},
            ],
            **common,
        ))

    # 3. 10-year real yield change over approximately one month.
    thr = settings.real_10y_change_1m_bps
    b = snapshot.benchmarks["us_treasury_real_10y"]
    ch = b.changes["approx_1_month"]
    common = dict(
        metric_unit="basis_points", threshold=f"|change| >= {to_str(thr)} bps", detected_at=detected_at,
        methodology=f"10Y real par yield ({b.spec.series_id}, {b.source}) latest observation minus the latest "
                    "observation on or before 30 calendar days earlier (within 7 days), x 100",
        data_freshness=[b.freshness.as_dict()],
        assumptions=["Approximately one month = 30 calendar days"],
        limitations=["Real CMT yields are TIPS-based benchmarks with their own liquidity premia", DESCRIPTIVE],
    )
    if ch.value_bps is None or b.freshness.status in (fr.MISSING, fr.UNAVAILABLE):
        out.append(ResearchObservation("real_10y_change_1m", "10Y real yield ~1-month change", False, False,
                                       metric_value=None, not_evaluated_reason="insufficient history", **common))
    else:
        out.append(ResearchObservation(
            "real_10y_change_1m", "10Y real yield ~1-month change", abs(ch.value_bps) >= thr, True,
            metric_value=to_str(ch.value_bps, 2),
            supporting_observations=[
                {"series": b.spec.series_id, "source": b.source, "date": str(b.observation_date),
                 "value_pct": to_str(b.value)},
                {"series": b.spec.series_id, "source": b.source, "date": str(ch.reference_date),
                 "value_pct": to_str(ch.reference_value)},
            ],
            **common,
        ))
    return out

