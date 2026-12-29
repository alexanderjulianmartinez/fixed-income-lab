"""Versioned export of fixed-income fund research: `exports/fund_research.v1.json`.

Separate from market_benchmarks.v1.json and capital_alternatives.v1.json (both unchanged). Every fund entry is
research-only and never acquisition-eligible; funds are listed in universe order and never ranked. Decimal values are
JSON strings; null means missing (never zero). See docs/fund-research-export.md.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from fixed_income_lab.exports.market_benchmarks import DecimalStr
from fixed_income_lab.research.fund_research import FundDesk, FundObservation, desk_dict
from fixed_income_lab.storage.files import atomic_write_json

SCHEMA_VERSION = "1.0"
FILENAME = "fund_research.v1.json"
SCHEMA_FILENAME = "fund_research.v1.schema.json"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CharacteristicOut(Strict):
    field: str
    label: str
    value: str
    unit: str
    as_of_date: date
    convention: str | None
    published_label: str
    source: str
    source_reference: str
    verification_status: str


class YieldOut(Strict):
    field: str
    value_pct: DecimalStr
    convention: str | None
    convention_label: str
    as_of_date: date
    source_reference: str
    verification_status: str
    comparable_effective_annual_pct: DecimalStr | None
    comparability: Literal["exact", "annualized_estimate", "unsupported"]
    conversion: str
    note: str


class DurationOut(Strict):
    type: str
    field: str
    years: DecimalStr
    as_of_date: date
    published_label: str
    source_reference: str


class CreditRowOut(Strict):
    label: str
    weight_pct: DecimalStr


class CreditOut(Strict):
    as_of_date: date | None
    breakdown: list[CreditRowOut]
    below_investment_grade_or_not_rated_pct: DecimalStr | None


class TaxOut(Strict):
    tax_character: str
    status: Literal["estimated", "range", "not_modeled"]
    effective_rate_pct: DecimalStr | None
    least_taxed_rate_pct: DecimalStr | None
    most_taxed_rate_pct: DecimalStr | None
    after_tax_yield_pct: DecimalStr | None
    after_tax_yield_low_pct: DecimalStr | None
    after_tax_yield_high_pct: DecimalStr | None
    basis: str
    formula: str
    notes: list[str]


class PeriodOut(Strict):
    period: str
    label: str
    start_date: date
    end_date: date
    total_return_pct: DecimalStr | None
    annualized_pct: DecimalStr | None
    status: Literal["ok", "insufficient_history"]
    note: str


class DrawdownOut(Strict):
    depth_pct: DecimalStr
    peak_date: date
    trough_date: date
    recovery_date: date | None
    current_from_peak_pct: DecimalStr


class PerformanceOut(Strict):
    series_kind: Literal["total_return", "price_return", "modeled_total_return"]
    series_label: str
    frequency: Literal["daily", "monthly"]
    first_date: date
    last_date: date
    inception_date: date | None
    source: str
    trailing: list[PeriodOut]
    volatility_3y_pct: DecimalStr | None
    volatility_full_history_pct: DecimalStr | None
    max_drawdown_full_history: DrawdownOut | None
    max_drawdown_3y: DrawdownOut | None
    notes: list[str]


class ScenarioRowOut(Strict):
    shift_bps: int
    estimated_price_change_pct: DecimalStr


class ScenariosOut(Strict):
    method: str
    duration_years: DecimalStr | None
    duration_type: str | None
    rows: list[ScenarioRowOut]


class FreshnessOut(Strict):
    status: str
    latest_observation_date: date | None
    business_days_elapsed: int | None
    detail: str


class QualityOut(Strict):
    characteristics_freshness: FreshnessOut | None
    history_freshness: FreshnessOut | None
    history_kind: str
    missing: list[str]
    conflicts: int


class FundOut(Strict):
    ticker: str
    name: str
    configured_name: str
    issuer: str
    instrument_type: Literal["etf", "money_market_fund"]
    category: str
    category_label: str
    data_adapter: Literal["ishares", "ssga", "manual"]
    issuer_url: str
    identity_verified_from_issuer: bool
    research_only: Literal[True]
    acquisition_eligible: Literal[False]
    characteristics: list[CharacteristicOut]
    standardized_yield: YieldOut | None
    duration: DurationOut | None
    expense_ratio_pct: DecimalStr | None
    credit_quality: CreditOut | None
    tax: TaxOut
    performance: PerformanceOut | None
    official_returns: list[CharacteristicOut]
    rate_scenarios: ScenariosOut | None
    distributions_trailing_12m_per_share: DecimalStr | None
    risks: list[str]
    liquidity: str
    data_quality: QualityOut


class ModeledOut(Strict):
    key: str
    label: str
    assumptions: str
    source: str
    frequency: Literal["daily", "monthly"]
    first_date: date
    last_date: date
    trailing: list[PeriodOut]
    modeled: Literal[True]


class AlternativeOut(Strict):
    name: str
    kind: Literal["market_benchmark", "cash_product"]
    published_yield_pct: DecimalStr | None
    yield_convention: str
    comparable_effective_annual_pct: DecimalStr | None
    comparability: Literal["exact", "annualized_estimate", "unsupported"]
    effective_tax_rate_pct: DecimalStr | None
    after_tax_yield_pct: DecimalStr | None
    observation_date: date | None
    verification_status: str
    source_reference: str


class ObservationOut(Strict):
    kind: str
    subject: str
    title: str
    detail: str
    supporting: list[str]


class FundResearchV1(Strict):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    source_lab: Literal["fixed_income_lab"] = "fixed_income_lab"
    generated_at: datetime
    as_of_date: date
    currency: Literal["USD"] = "USD"
    research_only: Literal[True]
    acquisition_eligible: Literal[False]
    ranked: Literal[False]
    capital_usd_hypothetical: DecimalStr
    tax_profile_status: str
    funds: list[FundOut]
    modeled_treasury_strategies: list[ModeledOut]
    cash_and_treasury_alternatives: list[AlternativeOut]
    observations: list[ObservationOut]
    limitations: list[str]
    warnings: list[str]


def build_export(desk: FundDesk, observations: list[FundObservation], generated_at: datetime) -> FundResearchV1:
    warnings = []
    if not desk.profile.is_confirmed:
        warnings.append(f"Tax profile is {desk.profile.status}: after-tax figures are illustrative.")
    no_data = [v.ticker for v in desk.views.values() if v.yield_obs is None and v.fund.is_fixed_income]
    if no_data:
        warnings.append(f"No standardized yield for {', '.join(no_data)} (no automated source; manual entry needed).")
    price_only = [v.ticker for v in desk.views.values() if v.series is not None and v.series.kind == "price_return"]
    if price_only:
        warnings.append(f"Performance for {', '.join(price_only)} is NAV price return only (excludes distributions).")
    return FundResearchV1(generated_at=generated_at, warnings=warnings, **desk_dict(desk, observations))


def json_schema() -> dict:
    return FundResearchV1.model_json_schema()


def write_export(desk: FundDesk, observations: list[FundObservation], generated_at: datetime,
                 exports_dir: Path) -> Path:
    data = build_export(desk, observations, generated_at).model_dump(mode="json")
    FundResearchV1.model_validate(data)
    path = exports_dir / FILENAME
    atomic_write_json(path, data)
    return path
