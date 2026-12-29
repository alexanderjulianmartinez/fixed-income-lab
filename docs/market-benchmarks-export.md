# Market benchmarks export contract: `market_benchmarks.v1.json`

A versioned JSON interface for downstream research tools (spreadsheets, notebooks, portfolio or planning
systems) that want Treasury benchmarks and cash comparisons with explicit conventions and provenance.

- **Producer:** Fixed Income Lab (`uv run fixed-income-lab export`, or as part of `daily`).
- **Location:** `exports/market_benchmarks.v1.json`.
- **Schema:** `schemas/market_benchmarks.v1.schema.json`, a JSON Schema generated from the Pydantic model in
  `src/fixed_income_lab/exports/market_benchmarks.py`. A test fails if the committed schema drifts from the
  model.
- **Status:** v1.1 (additive over v1.0; same filename).

### Changes in v1.1 (backward compatible)

- `source` may now be `"US_TREASURY"` as well as `"FRED"`. `benchmarks[]` still has one entry per
  `benchmark_id`, now holding the **preferred** source's observation (official Treasury unless FRED is
  strictly more recent). New fields on each benchmark: `preferred` and `alternate_sources[]`, giving the
  other source's value, date, series and data quality.
- New benchmarks `us_treasury_2m` and `us_treasury_4m` (official Treasury only).
- `source_observations[]`: every source series' latest observation, so source-specific dates are explicit.
- `derived_benchmarks[].source`: both legs always come from that one source.
- `cash_comparisons[]` adds `role` (`personal_holding`, `external_comparison`, `acceptance_test`, or `null`
  for benchmarks), `verification_status` and `source`.
- `cash_comparison_context` adds `capital_is_hypothetical` (always `true`), `recorded_personal_balance_usd`
  (`null` when none is recorded) and `assumptions[]`.
- `data_quality` adds `sources[]` (per-source latest observation, latest successful ingestion, current and
  failed series), `source_selection_rule` and `source_comparison` (overlap count, differing observations,
  largest difference, recent differences, and days Treasury has published but FRED has not yet).
- Hypothetical bond valuations are **not** exported.

Modeled capital alternatives (Treasury ladders vs cash, v0.3) are published in a separate contract,
[`capital_alternatives.v1.json`](capital-alternatives-export.md); this benchmark contract is unchanged.

## Guarantees

| Topic | Rule |
|---|---|
| Exact decimals | Every numeric financial value is a JSON **string** such as `"4.39"` or `"104.035"`. Parse it with a decimal type, not a float. `null` means unavailable. |
| Units | Explicit on every value: `annualized_percent`, `basis_points` or USD (`*_usd` fields). |
| Dates | `observation_date` is the date the source value refers to. `generated_at` is the UTC export time. `as_of_observation_date` is the latest nominal curve date (the 10Y anchor). |
| Observed vs calculated | `value_type: "observed"` marks a stored source value (benchmarks). `"calculated"` marks a value Fixed Income Lab derived (spreads, breakevens, cash comparisons). |
| Data quality | `current` or `stale` (US business-day rules), `missing` (nothing stored) or `unavailable` (the source does not publish the series). A stale value is still present and flagged. A missing value is `null`, never zero and never synthetic. |
| Provenance | Each benchmark carries `source`, `source_series`, `source_url`, the exact `source_reference` request and `ingested_at`. |
| Not executable | `executable_quote` and `acquisition_eligible` are always `false`. Par/CMT yields are curve-fitted benchmarks, not purchasable securities. |
| Atomic write | Written to a temp file, fsynced, then renamed. Readers never see a partial file. |
| Validation | The model is round-trip validated before anything is written. |

## Top-level fields

| Field | Meaning |
|---|---|
| `schema_version` | `"1.1"`. Additive changes bump the minor version; breaking changes bump the major version and the filename (`v2`). |
| `source_lab` | `"fixed_income_lab"` |
| `generated_at` | ISO 8601 UTC |
| `as_of_observation_date` | Latest nominal curve date |
| `currency` | `"USD"` |
| `semantics` | Human-readable notes restating these rules |
| `benchmarks[]` | One entry per benchmark id (preferred source), including unavailable ones (nominal `government_yield`, real `government_real_yield`), including unavailable ones (value `null`). Fields: `benchmark_id` (e.g. `us_treasury_10y`, `us_treasury_real_10y`), `maturity_months`, `value`, `unit`, `yield_convention`, `observation_date`, provenance, `data_quality`, `freshness_detail`, and `changes` (`one_observation`, `five_observations`, `approx_one_month`: `value_bps` plus `reference_date`). |
| `derived_benchmarks[]` | `us_treasury_10y_2y_spread` and `us_treasury_10y_3m_spread` (`basis_points`); `us_breakeven_proxy_5y` and `us_breakeven_proxy_10y` (`annualized_percent`, nominal − real; **not an inflation forecast**). Each lists `inputs` from the same `observation_date`, plus `methodology` and `changes`. |
| `cash_comparison_context` | Capital, tax profile status and label, rates, and the model description. Optional context. |
| `cash_comparisons[]` | Treasury benchmarks and the latest manual cash products: published yield and convention, comparable effective annual yield and its `comparability` (`exact`, `annualized_estimate` or `unsupported`), effective tax rate, after-tax yield, estimated income, `rankable`, and `caveats`. |
| `data_quality` | Latest successful ingestion, plus missing, stale and failed series. |
| `warnings[]` | For example, unavailable series and an unconfirmed tax profile. |

## Example downstream uses

The export suits cross-asset opportunity-cost comparisons, capital preservation alternatives,
financing cost research, maturity-specific hurdles, and tax-adjusted cash comparisons.

Fixed Income Lab holds **no allocation authority**. Consumers should check `data_quality` and
`cash_comparison_context.tax_profile_status` before using a value as a hurdle.
