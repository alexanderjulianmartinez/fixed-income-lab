"""Versioned export of credit market research: `exports/credit_research.v1.json` (v0.5).

Separate from the three existing contracts (unchanged). Observed market data and hypothetical calculations are kept
in separate top-level blocks. Research only: nothing here is executable or acquisition-eligible. ICE BofA data are
licensed for internal use only and Moody's data may not be redistributed; the export is a local file for the user's
own downstream tools and must not be published. Decimal values are JSON strings; null means missing. See
docs/credit-research-export.md.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from fixed_income_lab.config import Settings
from fixed_income_lab.exports.market_benchmarks import DecimalStr
from fixed_income_lab.research import credit as cr
from fixed_income_lab.research import credit_premium as cp
from fixed_income_lab.research import credit_scenarios as csn
from fixed_income_lab.storage.files import atomic_write_json

SCHEMA_VERSION = "1.0"
FILENAME = "credit_research.v1.json"
SCHEMA_FILENAME = "credit_research.v1.schema.json"
LICENSING_NOTICE = ("Contains ICE BofA index data (internal use only; no publication or redistribution to third "
                    "parties) and Moody's data (no reproduction or redistribution), retrieved from FRED. For the "
                    "user's own research only.")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChangeOut(Strict):
    observations: int
    prior_date: date | None
    prior_value: DecimalStr | None
    change: DecimalStr | None


class StatsOut(Strict):
    sample_start: date
    sample_end: date
    observation_count: int
    sample_years: DecimalStr
    short_sample: bool
    mean: DecimalStr
    median: DecimalStr
    minimum: DecimalStr
    minimum_date: date
    maximum: DecimalStr
    maximum_date: date
    latest_percentile: DecimalStr
    latest_zscore: DecimalStr | None
    rolling_mean_63_obs: DecimalStr | None


class FreshnessOut(Strict):
    status: str
    latest_observation_date: date | None
    business_days_elapsed: int | None
    detail: str


class BenchmarkOut(Strict):
    id: str
    label: str
    metric: Literal["oas", "effective_yield", "yield", "yield_spread", "total_return_index", "differential"]
    metric_label: str
    segment: str | None
    segment_label: str | None
    credit_grade: Literal["investment_grade", "high_yield"] | None
    provider: str
    unit: Literal["bps", "percent", "index"]
    source_unit: Literal["percent", "index"] | None
    unit_conversion: str
    frequency: str
    source_definition: str
    licensing: str
    latest_value: DecimalStr | None
    latest_date: date | None
    changes: list[ChangeOut]
    statistics: StatsOut | None
    freshness: FreshnessOut
    availability: str
    missing_rows: int
    revisions: int


class ObservationOut(Strict):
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


class ObservedOut(Strict):
    benchmarks: list[BenchmarkOut]
    differentials: list[BenchmarkOut]


class PremiumOut(Strict):
    hypothetical: Literal[True]
    spread_bps: DecimalStr
    spread_source: str
    default_probability_pct: DecimalStr
    recovery_pct: DecimalStr
    assumption_basis: Literal["user_assumption"]
    loss_given_default_pct: DecimalStr
    expected_loss_bps: DecimalStr
    residual_spread_bps: DecimalStr
    breakeven_default_probability_pct: DecimalStr | None
    formula: str
    interpretation: str


class FundEffectOut(Strict):
    ticker: str
    category: str
    rate_duration_years: DecimalStr | None
    rate_duration_type: str
    spread_duration_years: DecimalStr | None
    spread_basis: str
    rate_effect_pct: DecimalStr | None
    spread_effect_pct: DecimalStr | None
    total_pct: DecimalStr | None
    notes: list[str]


class ScenarioOut(Strict):
    hypothetical: Literal[True]
    key: str
    name: str
    government_yield_change_bps: DecimalStr
    ig_spread_change_bps: DecimalStr
    hy_spread_change_bps: DecimalStr
    funds: list[FundEffectOut]


class HypotheticalOut(Strict):
    note: str
    credit_premium_example: PremiumOut | None
    scenarios: list[ScenarioOut]
    scenario_method: str


class CreditResearchV1(Strict):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    source_lab: Literal["fixed_income_lab"] = "fixed_income_lab"
    generated_at: datetime
    as_of_date: date
    research_only: Literal[True]
    executable: Literal[False]
    acquisition_eligible: Literal[False]
    licensing_notice: str
    observed: ObservedOut
    observations: list[ObservationOut]
    hypothetical: HypotheticalOut
    limitations: list[str]
    warnings: list[str]


def _s(v: Decimal | None, places: int = 4) -> str | None:
    return None if v is None else str(v.quantize(Decimal(1).scaleb(-places)))


def premium_example(desk: cr.CreditDesk, settings: Settings) -> dict | None:
    hy = desk.series.get("BAMLH0A0HYM2")
    if hy is None or not hy.points:
        return None
    i = cp.PremiumInputs(hy.latest[1], settings.credit.premium_default_probability_pct,
                         settings.credit.premium_recovery_pct, Decimal(10000),
                         f"observed: ICE BofA US High Yield OAS (FRED BAMLH0A0HYM2) on {hy.latest[0]}")
    r = cp.premium(i)
    return {"hypothetical": True, "spread_bps": str(i.spread_bps), "spread_source": i.spread_source,
            "default_probability_pct": str(i.default_probability_pct), "recovery_pct": str(i.recovery_pct),
            "assumption_basis": "user_assumption", "loss_given_default_pct": str(r.lgd_pct),
            "expected_loss_bps": _s(r.expected_loss_bps), "residual_spread_bps": _s(r.residual_bps),
            "breakeven_default_probability_pct": _s(r.breakeven_pd_pct),
            "formula": "expected loss = default probability × (1 − recovery); residual = spread − expected loss",
            "interpretation": cp.NOT_PROFIT}


def scenarios_block(settings: Settings, fund_views: dict | None) -> list[dict]:
    out = []
    for sc in csn.parse_scenarios(list(settings.credit.scenarios)):
        effects = csn.fund_effects(fund_views or {}, sc, settings.credit.scenario_funds)
        out.append({"hypothetical": True, "key": sc.key, "name": sc.name,
                    "government_yield_change_bps": str(sc.government_bps),
                    "ig_spread_change_bps": str(sc.ig_spread_bps),
                    "hy_spread_change_bps": str(sc.hy_spread_bps),
                    "funds": [{"ticker": e.ticker, "category": e.category,
                               "rate_duration_years": _s(e.rate_duration, 5),
                               "rate_duration_type": e.rate_duration_label,
                               "spread_duration_years": _s(e.spread_duration, 5), "spread_basis": e.spread_basis,
                               "rate_effect_pct": _s(e.rate_effect_pct), "spread_effect_pct": _s(e.spread_effect_pct),
                               "total_pct": _s(e.total_pct), "notes": list(e.notes)} for e in effects]})
    return out


def build_export(desk: cr.CreditDesk, observations: list[cr.CreditObservation], settings: Settings,
                 generated_at: datetime, fund_views: dict | None = None) -> CreditResearchV1:
    missing = [s.key for s in desk.series.values() if not s.points]
    warnings = []
    if missing:
        warnings.append(f"No stored observations for {', '.join(missing)} (fetch refused or not yet retrieved).")
    short = [s.key for s in desk.series.values() if s.stats and s.stats.short_sample]
    if short:
        warnings.append(f"Short samples (not a full credit cycle): {', '.join(short)}.")
    return CreditResearchV1(
        generated_at=generated_at, as_of_date=desk.today, research_only=True, executable=False,
        acquisition_eligible=False, licensing_notice=LICENSING_NOTICE,
        observed={"benchmarks": [cr.state_dict(s) for s in desk.series.values()],
                  "differentials": [cr.state_dict(s) for s in desk.differentials.values()]},
        observations=[cr.observation_dict(o) for o in observations],
        hypothetical={"note": "Hypothetical calculations from user assumptions; not market observations, forecasts "
                              "or recommendations.", "credit_premium_example": premium_example(desk, settings),
                      "scenarios": scenarios_block(settings, fund_views), "scenario_method": csn.__doc__.strip()
                      .split("\n\n")[1].strip() + " " + csn.LIMITS},
        limitations=list(cr.LIMITATIONS), warnings=warnings)


def json_schema() -> dict:
    return CreditResearchV1.model_json_schema()


def write_export(desk: cr.CreditDesk, observations: list[cr.CreditObservation], settings: Settings,
                 generated_at: datetime, exports_dir: Path, fund_views: dict | None = None) -> Path:
    data = build_export(desk, observations, settings, generated_at, fund_views).model_dump(mode="json")
    CreditResearchV1.model_validate(data)
    path = exports_dir / FILENAME
    atomic_write_json(path, data)
    return path
