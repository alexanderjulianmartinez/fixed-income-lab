"""Versioned export of modeled capital alternatives: `exports/capital_alternatives.v1.json`.

Separate from the market benchmark contract (market_benchmarks.v1.json is unchanged). Every strategy is
hypothetical, benchmark-based and never executable or acquisition-eligible. Decimal values are JSON strings.
See docs/capital-alternatives-export.md.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from fixed_income_lab.exports.market_benchmarks import DecimalStr
from fixed_income_lab.research.ladders import Comparison, comparison_dict
from fixed_income_lab.storage.files import atomic_write_json

SCHEMA_VERSION = "1.0"
FILENAME = "capital_alternatives.v1.json"
SCHEMA_FILENAME = "capital_alternatives.v1.schema.json"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CashRateOut(Strict):
    apy_pct: DecimalStr
    label: str
    verification_status: str
    observation_date: date | None


class TaxOut(Strict):
    profile_status: str
    profile_label: str
    treasury_interest_rate_pct: DecimalStr
    cash_interest_rate_pct: DecimalStr


class ReinvestmentOut(Strict):
    mode: Literal["gross_reinvested", "after_tax_reinvested", "interest_distributed"]
    rolling: bool
    scenario_effective_date: date
    cash_follows_scenario: bool


class BenchmarkInput(Strict):
    term: str
    bill: str
    benchmark_id: str
    value_pct: DecimalStr | None
    convention: str
    series_id: str | None
    source: str | None
    observation_date: date | None
    data_quality: str


class BillAllocation(Strict):
    term: str
    bill: str
    amount_usd: DecimalStr


class Allocation(Strict):
    capital_usd: DecimalStr
    cash_usd: DecimalStr
    treasury_bills: list[BillAllocation]


class Liquidity(Strict):
    immediately_accessible_usd: DecimalStr
    minimum_required_usd: DecimalStr
    shortfall_usd: DecimalStr


class Purchase(Strict):
    term: str
    bill: str
    purchase_date: date
    modeled_maturity_date: date
    benchmark_yield_pct: DecimalStr
    yield_series: str | None
    yield_source: str | None
    yield_observation_date: date | None
    modeled_price_per_100: DecimalStr
    purchase_cost_usd: DecimalStr
    modeled_maturity_proceeds_usd: DecimalStr
    modeled_interest_usd: DecimalStr


class CashFlowOut(Strict):
    date: date
    kind: Literal["maturity", "reinvested", "to_cash"]
    term: str | None
    amount_usd: DecimalStr
    detail: str


class Income(Strict):
    gross_usd: DecimalStr
    treasury_interest_usd: DecimalStr
    treasury_interest_accrued_on_open_bills_usd: DecimalStr
    cash_interest_usd: DecimalStr
    estimated_tax_usd: DecimalStr
    after_tax_usd: DecimalStr
    gross_annualized_pct: DecimalStr | None
    after_tax_annualized_pct: DecimalStr | None


class Wam(Strict):
    invested: DecimalStr | None
    including_cash: DecimalStr | None


class ReinvestmentExposure(Strict):
    reinvestments: int
    reinvested_usd: DecimalStr
    income_at_rates_fixed_at_start_usd: DecimalStr
    variable_rate_income_share_pct: DecimalStr | None


class MarketValueRisk(Strict):
    mark_to_market_change_plus_100bp_usd: DecimalStr
    note: str


class AvailabilityOut(Strict):
    date: date
    accessible_cash_usd: DecimalStr
    rollable_usd: DecimalStr
    accessible_if_rolling_stopped_usd: DecimalStr
    locked_until_maturity_usd: DecimalStr
    invested_accreted_usd: DecimalStr
    total_usd: DecimalStr


class StrategyOut(Strict):
    strategy_id: str
    label: str
    kind: Literal["cash_only", "single_maturity", "equal_ladder", "custom_ladder", "cash_and_ladder"]
    rolling: bool
    note: str
    hypothetical: Literal[True]
    executable: Literal[False]
    acquisition_eligible: Literal[False]
    modeled: bool
    unavailable_reason: str | None
    warnings: list[str]
    allocation: Allocation
    liquidity: Liquidity
    initial_purchases: list[Purchase] = []
    maturity_cash_flows: list[CashFlowOut] = []
    income: Income | None = None
    weighted_average_maturity_days: Wam | None = None
    reinvestment_exposure: ReinvestmentExposure | None = None
    market_value_risk: MarketValueRisk | None = None
    capital_availability: list[AvailabilityOut] = []
    at_horizon: AvailabilityOut | None = None


class ScenarioResult(Strict):
    strategy_id: str
    after_tax_income_usd: DecimalStr | None
    gross_income_usd: DecimalStr | None
    accessible_if_rolling_stopped_at_horizon_usd: DecimalStr | None
    availability: list[AvailabilityOut]


class ScenarioOut(Strict):
    shift_bps: int
    results: list[ScenarioResult]


class TaxModeResult(Strict):
    mode: str
    description: str
    gross_income_usd: DecimalStr | None
    estimated_tax_usd: DecimalStr | None
    after_tax_income_usd: DecimalStr | None


class TaxConventions(Strict):
    strategy_id: str
    results: list[TaxModeResult]


class Maturity(Strict):
    date: date
    term: str
    amount_usd: DecimalStr


class MatchOut(Strict):
    name: str
    amount_usd: DecimalStr
    date: date
    basis: str
    evaluated: bool
    accessible_cash_usd: DecimalStr | None
    accessible_if_rolling_stopped_usd: DecimalStr | None
    remaining_invested_locked_usd: DecimalStr | None
    scheduled_maturities_before: list[Maturity]
    shortfall_usd: DecimalStr | None
    cumulative_required_usd: DecimalStr | None
    cumulative_shortfall_usd: DecimalStr | None
    depends_on_early_liquidation: bool
    insufficient_capital: bool
    flags: list[str]


class StrategyMatches(Strict):
    strategy_id: str
    matches: list[MatchOut]


class CapitalAlternativesV1(Strict):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    source_lab: Literal["fixed_income_lab"] = "fixed_income_lab"
    generated_at: datetime
    as_of_observation_date: date | None
    currency: Literal["USD"] = "USD"
    hypothetical: Literal[True]
    start_date: date
    horizon_end: date
    capital_usd: DecimalStr
    capital_basis: Literal["hypothetical"]
    cash_rate: CashRateOut
    tax: TaxOut
    reinvestment: ReinvestmentOut
    benchmark_inputs: list[BenchmarkInput]
    assumptions: list[str]
    strategies: list[StrategyOut]
    scenarios: list[ScenarioOut]
    tax_conventions: TaxConventions
    requirements: list[StrategyMatches]
    limitations: list[str]
    note: str
    warnings: list[str]


def build_export(comp: Comparison, generated_at: datetime, as_of: date | None) -> CapitalAlternativesV1:
    warnings = []
    if comp.inputs.cash.verification not in ("published_source", "user_confirmed"):
        warnings.append(f"Cash APY is {comp.inputs.cash.verification}: cash results are illustrative.")
    if not comp.inputs.profile.is_confirmed:
        warnings.append(f"Tax profile is {comp.inputs.profile.status}: after-tax figures are illustrative.")
    if not comp.requirements:
        warnings.append("No capital buckets with amounts and dates are configured: requirement matching is empty.")
    warnings += [f"{r.spec.strategy_id}: {r.unavailable}" for r in comp.results.values() if not r.ok]
    return CapitalAlternativesV1(generated_at=generated_at, as_of_observation_date=as_of, warnings=warnings,
                                 **comparison_dict(comp))


def json_schema() -> dict:
    return CapitalAlternativesV1.model_json_schema()


def write_export(comp: Comparison, generated_at: datetime, as_of: date | None, exports_dir: Path) -> Path:
    data = build_export(comp, generated_at, as_of).model_dump(mode="json")
    CapitalAlternativesV1.model_validate(data)
    path = exports_dir / FILENAME
    atomic_write_json(path, data)
    return path
