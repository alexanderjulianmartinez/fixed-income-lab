# Fund research export: `fund_research.v1.json`

- **Producer:** Fixed Income Lab (`uv run fixed-income-lab export`, or as part of `daily`).
- **Location:** `exports/fund_research.v1.json`, also served at `/exports/fund_research.v1.json`.
- **Schema:** `schemas/fund_research.v1.schema.json`, generated from the Pydantic model in
  `src/fixed_income_lab/exports/fund_research.py`. A test fails if the committed schema drifts.
- **Status:** v1.0 (added in Fixed Income Lab v0.4). Separate from `market_benchmarks.v1.json` and
  `capital_alternatives.v1.json`, whose contracts are unchanged.
- **Inputs:** the research universe in `config/funds.toml`, stored fund observations (manual entries and CSV
  imports), stored return and price series, official Treasury par yields (modeled strategies), the Cash
  Desk and the tax profile.

## Guarantees

| Topic | Rule |
|---|---|
| Research only | Top level: `research_only: true`, `acquisition_eligible: false`, `ranked: false`. Every fund: `research_only: true`, `acquisition_eligible: false`. Funds appear in universe order, never sorted by yield or return. Nothing is a recommendation or a quote. |
| Exact decimals | Rates, prices and returns are JSON strings (`"4.7831"`). `null` means missing or not computed, never zero. |
| Conventions | `standardized_yield` keeps the published value and its `convention` (`sec_30day_yield`, `sec_7day_yield`, …). `comparable_effective_annual_pct` is filled only when the conversion is `exact` or `annualized_estimate`; `conversion` shows the formula. Distribution yields and portfolio YTM appear among `characteristics` and are never converted. |
| Provenance | Every characteristic has `source`, `source_reference` (URL or description), `verification_status`, `published_label` and `as_of_date`. |
| Performance | `performance.series_kind` is `total_return` (issuer series) or `price_return` (NAV only, excludes distributions; the notes say why and from when). No period starts before inception; unavailable periods have `status: "insufficient_history"`. |
| Modeled strategies | `modeled_treasury_strategies[]` are labelled `modeled: true` with their assumptions, built from one official source, and never mixed into fund rows. |
| Duration scenarios | `rate_scenarios` gives −duration × Δy for the configured shifts, with the duration type and as-of date. First order, parallel shift; credit spreads not modeled; an ETF has no maturity date. |
| Tax | `tax.status` is `estimated` (verified disclosure, or a fully-taxable simplified estimate), `range` (disclosure missing: least- and most-taxed bounds, no point estimate) or `not_modeled`. `basis`, `formula` and `notes` explain it. The tax profile status is repeated at the top level. |
| Limitations | `limitations[]` and `warnings[]` (illustrative tax profile, funds without yields, price-only performance). |

## Top-level fields

| Field | Meaning |
|---|---|
| `schema_version` | `"1.0"` |
| `generated_at`, `as_of_date` | Export time (UTC) and the desk date (local) |
| `capital_usd_hypothetical`, `tax_profile_status` | Capital used for income examples; tax profile status |
| `funds[]` | Identifiers (`ticker`, `name` from the issuer when available, `configured_name`, `issuer`, `issuer_url`, `identity_verified_from_issuer`), classification (`instrument_type`, `category`, `category_label`, `data_adapter`), `characteristics[]` (latest observation per field), `standardized_yield`, `duration`, `expense_ratio_pct`, `credit_quality` (breakdown and the below-investment-grade-or-not-rated share), `tax`, `performance` (trailing 1M/3M/YTD/1Y/3Y/5Y, volatility, maximum drawdowns), `official_returns[]` (issuer-published NAV returns, State Street), `rate_scenarios`, `distributions_trailing_12m_per_share`, `risks[]`, `liquidity`, `data_quality` (freshness, missing items, conflicts) |
| `modeled_treasury_strategies[]` | `key`, `label`, `assumptions`, source series, date range and trailing returns |
| `cash_and_treasury_alternatives[]` | Cash Desk rows (Treasury benchmarks and cash products) with conventions, comparable yields, tax rate, after-tax yield and verification |
| `observations[]` | Descriptive research observations (yield and duration changes, drawdowns, Treasury-vs-corporate SEC-yield differences, stale or missing data, conflicts) |
