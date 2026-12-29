"""Versioned market benchmark export for downstream research tools: `exports/market_benchmarks.v1.json`.

Contract (see docs/market-benchmarks-export.md). v1.1 is additive over v1.0: `benchmarks[]` still holds one entry
per benchmark id (now from the preferred source, which can be US_TREASURY), and new fields expose every
source-specific observation, source freshness, discrepancies and cash assumptions.

- Decimal values are JSON strings (exact), never floats. Unavailable values are null.
- Observation dates are separate from the generation timestamp.
- value_type distinguishes observed source values from calculated values.
- Every benchmark is a non-executable reference: executable_quote and acquisition_eligible are always false.
- Written atomically; validated against the Pydantic model before writing.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from fixed_income_lab.decimals import to_str
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import Change
from fixed_income_lab.market.series import REAL, benchmark_ids
from fixed_income_lab.reports.daily import ResearchContext, cash_assumptions
from fixed_income_lab.storage.files import atomic_write_json

SCHEMA_VERSION = "1.1"
FILENAME = "market_benchmarks.v1.json"
SCHEMA_FILENAME = "market_benchmarks.v1.schema.json"

DecimalStr = Annotated[str, StringConstraints(pattern=r"^-?\d+(\.\d+)?$")]
Quality = Literal["current", "stale", "missing", "unavailable"]
Source = Literal["FRED", "US_TREASURY"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChangeOut(Strict):
    value_bps: DecimalStr | None
    reference_date: date | None


class Changes(Strict):
    one_observation: ChangeOut
    five_observations: ChangeOut
    approx_one_month: ChangeOut


class AlternateObservation(Strict):
    source: Source
    source_series: str
    value: DecimalStr | None
    observation_date: date | None
    data_quality: Quality


class Benchmark(Strict):
    benchmark_id: str
    category: Literal["government_yield", "government_real_yield"]
    instrument: Literal["us_treasury_constant_maturity_benchmark"] = "us_treasury_constant_maturity_benchmark"
    maturity_months: int
    value: DecimalStr | None
    value_type: Literal["observed"] = "observed"
    unit: Literal["annualized_percent"] = "annualized_percent"
    yield_convention: Literal["constant_maturity_par_yield", "constant_maturity_real_par_yield"]
    observation_date: date | None
    source: Source
    source_series: str
    source_url: str
    source_reference: str | None = Field(description="exact request the stored value came from")
    ingested_at: str | None
    executable_quote: Literal[False] = False
    acquisition_eligible: Literal[False] = False
    data_quality: Quality
    freshness_detail: str
    changes: Changes
    preferred: bool = Field(description="true if this source is the one selected for current reporting")
    alternate_sources: list[AlternateObservation] = Field(default_factory=list)


class DerivedInput(Strict):
    source_series: str
    value: DecimalStr
    unit: Literal["annualized_percent"] = "annualized_percent"


class DerivedBenchmark(Strict):
    benchmark_id: str
    kind: Literal["curve_spread", "breakeven_inflation_proxy"]
    source: Source
    value: DecimalStr | None
    value_type: Literal["calculated"] = "calculated"
    unit: Literal["basis_points", "annualized_percent"]
    observation_date: date | None
    inputs: list[DerivedInput]
    methodology: str
    interpretation: str
    data_quality: Quality
    changes: Changes


class CashComparison(Strict):
    kind: Literal["market_benchmark", "cash_product"]
    role: Literal["government_yield_benchmark", "personal_holding", "external_comparison", "acceptance_test"]
    verification_status: str
    source: Source | None
    name: str
    provider: str | None
    category: str
    published_yield: DecimalStr | None
    published_unit: Literal["annualized_percent"] = "annualized_percent"
    yield_convention: str
    comparable_annual_yield: DecimalStr | None
    comparable_basis: Literal["effective_annual_yield_percent"] = "effective_annual_yield_percent"
    comparability: Literal["exact", "annualized_estimate", "unsupported"]
    effective_tax_rate_pct: DecimalStr | None
    tax_treatment_basis: str
    after_tax_yield: DecimalStr | None
    estimated_annual_after_tax_income_usd: DecimalStr | None
    observation_date: date | None
    data_quality: Quality
    value_type: Literal["calculated"] = "calculated"
    rankable: bool
    caveats: list[str]
    executable_quote: Literal[False] = False
    acquisition_eligible: Literal[False] = False


class CashContext(Strict):
    capital_usd: DecimalStr
    tax_profile_status: str
    tax_profile_label: str
    tax_rates_pct: dict[str, DecimalStr]
    niit_applies: bool
    model: str
    capital_is_hypothetical: Literal[True] = True
    recorded_personal_balance_usd: DecimalStr | None
    assumptions: list[str]


class SourceStatus(Strict):
    source: Source
    latest_observation_date: date | None
    latest_successful_ingestion: str | None
    series_current: int
    series_total: int
    failed_series: list[str]


class SourceComparisonOut(Strict):
    overlapping_observations: int
    differing_observations: int
    max_abs_diff_bps: DecimalStr | None
    recent_differences: list[dict[str, str]]
    note: str


class DataQuality(Strict):
    latest_successful_ingestion: str | None
    sources: list[SourceStatus]
    source_selection_rule: str
    source_comparison: SourceComparisonOut
    missing_series: list[str]
    stale_series: list[str]
    source_failures: list[str]


class MarketBenchmarksV1(Strict):
    schema_version: Literal["1.1"] = "1.1"
    source_lab: Literal["fixed_income_lab"] = "fixed_income_lab"
    generated_at: datetime
    as_of_observation_date: date | None
    currency: Literal["USD"] = "USD"
    semantics: dict[str, str]
    benchmarks: list[Benchmark]
    source_observations: list[Benchmark]
    derived_benchmarks: list[DerivedBenchmark]
    cash_comparison_context: CashContext | None
    cash_comparisons: list[CashComparison]
    data_quality: DataQuality
    warnings: list[str]


SEMANTICS = {
    "decimals": "Decimal values are JSON strings to preserve exact precision; null means unavailable.",
    "benchmarks": "US Treasury par / constant-maturity benchmark yields, one per benchmark_id from the preferred "
                  "source; interpolated reference rates, not quotes for purchasable securities.",
    "source_observations": "Every source-specific series (US_TREASURY official and FRED). Sources are never "
                           "merged; differing overlapping values are reported in data_quality.source_comparison.",
    "observation_date": "Date the source value refers to; distinct from generated_at.",
    "value_type": "observed = stored source value; calculated = derived by Fixed Income Lab.",
    "data_quality": "current/stale use US business-day freshness rules; missing = no stored data; "
                    "unavailable = source does not publish the series.",
    "cash_comparisons": "Optional context; after-tax values use a simplified marginal-rate model and the stated "
                        "tax profile status. Not personalized tax advice.",
    "authority": "Fixed Income Lab quantifies alternatives only; it holds no allocation authority. Nothing in "
                 "this file is a recommendation or acquisition instruction.",
}


def _changes(ch: dict[str, Change]) -> Changes:
    def one(c: Change) -> ChangeOut:
        return ChangeOut(value_bps=to_str(c.value_bps, 2) if c.value_bps is not None else None,
                         reference_date=c.reference_date)
    return Changes(one_observation=one(ch["1_observation"]), five_observations=one(ch["5_observations"]),
                   approx_one_month=one(ch["approx_1_month"]))


def _benchmark(b, preferred: bool, alternates=()) -> Benchmark:
    return Benchmark(
        benchmark_id=b.spec.benchmark_id,
        category="government_real_yield" if b.spec.category == REAL else "government_yield",
        maturity_months=b.spec.maturity_months, value=to_str(b.value),
        yield_convention=b.spec.yield_convention, observation_date=b.observation_date,
        source=b.source, source_series=b.spec.series_id, source_url=b.spec.source_url,
        source_reference=b.source_reference, ingested_at=b.ingested_at, data_quality=b.freshness.status,
        freshness_detail=b.freshness.detail, changes=_changes(b.changes), preferred=preferred,
        alternate_sources=[AlternateObservation(source=a.source, source_series=a.spec.series_id, value=to_str(a.value),
                                                observation_date=a.observation_date, data_quality=a.freshness.status)
                           for a in alternates],
    )


def build_export(ctx: ResearchContext) -> MarketBenchmarksV1:
    snap, desk = ctx.snapshot, ctx.desk
    warnings: list[str] = []
    benchmarks = []
    for bid in benchmark_ids():
        b = snap.benchmarks[bid]
        if b.freshness.status != fr.CURRENT:
            warnings.append(f"{bid}: {b.freshness.status} in preferred source {b.source} — {b.freshness.detail}")
        benchmarks.append(_benchmark(b, True, snap.alternates.get(bid, [])))
    preferred_ids = {b.spec.series_id for b in snap.benchmarks.values()}
    source_obs = [_benchmark(b, b.spec.series_id in preferred_ids) for b in snap.series.values()]
    for b in snap.series.values():
        if b.freshness.status == fr.UNAVAILABLE:
            warnings.append(f"{b.spec.series_id} ({b.source}): not published by the source")
    derived = []
    for d in snap.derived.values():
        is_spread = d.spec.kind == "curve_spread"
        derived.append(DerivedBenchmark(
            benchmark_id=d.spec.benchmark_id,
            kind="curve_spread" if is_spread else "breakeven_inflation_proxy",
            source=d.source,
            value=to_str(d.value, 2) if d.value is not None else None,
            unit="basis_points" if is_spread else "annualized_percent",
            observation_date=d.observation_date,
            inputs=[DerivedInput(source_series=d.input_series[k], value=to_str(v)) for k, v in d.inputs.items()],
            methodology=d.spec.methodology,
            interpretation="Treasury curve slope" if is_spread else
            "Market-implied breakeven proxy (nominal minus real); not an inflation forecast",
            data_quality=d.freshness.status, changes=_changes(d.changes),
        ))
    p = desk.tax_profile
    if not p.is_confirmed:
        warnings.append(f"Tax profile is {p.status}: after-tax cash comparisons are illustrative.")
    cash = [CashComparison(
        kind=r.kind,
        role=r.role if r.kind == "cash_product" else "government_yield_benchmark",
        verification_status=r.verification_status if r.kind == "cash_product" else "official_source_observation",
        source=r.source, name=r.name, provider=r.provider, category=r.category,
        published_yield=to_str(r.published_yield), yield_convention=r.yield_convention,
        comparable_annual_yield=to_str(r.comparable.value, 6) if r.comparable.value is not None else None,
        comparability=r.comparable.comparability, effective_tax_rate_pct=to_str(r.effective_tax_rate, 4),
        tax_treatment_basis=r.tax_treatment.basis,
        after_tax_yield=to_str(r.after_tax_yield, 6) if r.after_tax_yield is not None else None,
        estimated_annual_after_tax_income_usd=to_str(r.annual_income),
        observation_date=r.observation_date, data_quality=r.freshness.status, rankable=r.eligible,
        caveats=r.caveats + [f"not rankable: {x}" for x in r.ineligible_reasons],
    ) for r in desk.rows]
    dq = ctx.data_quality
    sc = dq["source_comparison"]
    return MarketBenchmarksV1(
        generated_at=ctx.generated_at,
        as_of_observation_date=ctx.nominal.curve_date,
        semantics=SEMANTICS,
        benchmarks=benchmarks,
        source_observations=source_obs,
        derived_benchmarks=derived,
        cash_comparison_context=CashContext(
            capital_usd=to_str(desk.capital_usd, 2), tax_profile_status=p.status, tax_profile_label=p.label,
            tax_rates_pct={"federal": to_str(p.federal_ordinary_rate), "state": to_str(p.state_rate),
                           "local": to_str(p.local_rate), "niit": to_str(p.niit_rate)},
            niit_applies=p.niit_applies,
            model="after_tax = comparable_yield x (1 - effective_tax_rate); simplified marginal-rate model",
            recorded_personal_balance_usd=to_str(desk.recorded_personal_balance),
            assumptions=cash_assumptions(desk)),
        cash_comparisons=cash,
        data_quality=DataQuality(
            latest_successful_ingestion=dq["latest_successful_ingestion"],
            sources=[SourceStatus(**{k: s[k] for k in SourceStatus.model_fields}) for s in dq["sources"]],
            source_selection_rule=dq["source_selection_rule"],
            source_comparison=SourceComparisonOut(
                overlapping_observations=sc["overlapping_observations"],
                differing_observations=sc["differing_observations"], max_abs_diff_bps=sc["max_abs_diff_bps"],
                recent_differences=sc["recent_differences"], note=sc["note"]),
            missing_series=dq["missing_series"], stale_series=dq["stale_series"],
            source_failures=[f"{f['series_id']}: {f['error']}" for f in dq["source_failures"]]),
        warnings=warnings,
    )


def json_schema() -> dict:
    return MarketBenchmarksV1.model_json_schema()


def write_export(ctx: ResearchContext, exports_dir: Path) -> Path:
    model = build_export(ctx)
    data = model.model_dump(mode="json")
    MarketBenchmarksV1.model_validate(data)  # round-trip validation before anything is written
    path = exports_dir / FILENAME
    atomic_write_json(path, data)
    return path

