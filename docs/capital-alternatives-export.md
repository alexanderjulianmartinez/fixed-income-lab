# Export contract: `capital_alternatives.v1.json`

- **Producer:** Fixed Income Lab (`uv run fixed-income-lab export`, or as part of `daily`).
- **Location:** `exports/capital_alternatives.v1.json`, also served at `/exports/capital_alternatives.v1.json`.
- **Schema:** `schemas/capital_alternatives.v1.schema.json`, generated from the Pydantic model in
  `src/fixed_income_lab/exports/capital_alternatives.py`. A test fails if the committed schema drifts.
- **Status:** v1.0 (added in Fixed Income Lab v0.3). It is separate from `market_benchmarks.v1.json`, whose
  contract is unchanged.
- **Inputs:** the `[capital_maturity]` defaults in `config/settings.toml`, `[cash_desk] default_capital_usd`
  (hypothetical capital), the latest APY of a product marked as your own holding, the tax profile, the latest Treasury bill
  benchmarks and any configured capital buckets.

## Guarantees

| Topic | Rule |
|---|---|
| Hypothetical | Top-level `hypothetical: true` and `capital_basis: "hypothetical"`. Every strategy has `hypothetical: true`, `executable: false`, `acquisition_eligible: false`. Nothing here is an opportunity, a quote or a recommendation. |
| Exact decimals | Money and rates are JSON strings (`"1006.96"`). `null` means not computed or unavailable. |
| Provenance | `benchmark_inputs[]` gives each bill term's benchmark id, series, source, observation date and data quality. Each initial purchase repeats the yield series and observation date it used. |
| Missing data | A strategy whose benchmark is missing has `modeled: false` and an `unavailable_reason`. No substitute or interpolated yields are used. |
| Assumptions | `cash_rate` (with `verification_status`), `tax` (profile status and rates), `reinvestment` (mode, rolling, scenario effective date, cash pass-through) and `assumptions[]` in plain language. |
| Limitations | `limitations[]`: benchmark-based model, modeled dates, fractional face amounts, variable bank rates, marginal-rate tax model, early liquidation not modeled, withdrawals not simulated. |
| No ranking | Strategies are listed in a fixed order and never ranked. |

## Top-level fields

| Field | Meaning |
|---|---|
| `schema_version` | `"1.0"` |
| `generated_at`, `as_of_observation_date` | Export time (UTC) and latest nominal curve date |
| `start_date`, `horizon_end`, `capital_usd` | Modeling window and hypothetical capital |
| `strategies[]` | `strategy_id` (`cash_only`, `single_<term>`, `equal_ladder`, `custom_ladder`, `cash_and_ladder`), `allocation`, `liquidity` (immediate cash, minimum, shortfall), `initial_purchases[]` (modeled maturity, yield, price per 100, cost, proceeds), `maturity_cash_flows[]` (maturity / reinvested / to_cash events), `income` (gross, Treasury and cash interest, accrued on open bills, estimated tax, after-tax, annualized), `weighted_average_maturity_days`, `reinvestment_exposure`, `market_value_risk` (+100 bp mark-to-market of the initial bills), `capital_availability[]` (start and checkpoints) and `at_horizon` |
| `scenarios[]` | For each shift (−200 … +200 bp): per-strategy after-tax and gross income, capital accessible at the horizon and availability at the checkpoints |
| `tax_conventions` | One strategy computed under `gross_reinvested`, `after_tax_reinvested` and `interest_distributed` |
| `requirements[]` | Per strategy: requirement matches for configured buckets (accessible, shortfall, cumulative need, locked capital, maturities before, `depends_on_early_liquidation`, `insufficient_capital`, flags) |
| `warnings[]` | For example: unconfirmed cash APY, illustrative tax profile, no buckets configured |

Availability fields: `accessible_cash_usd` (cash, plus any set-aside or distributed interest),
`rollable_usd` (proceeds of rolled bills that could be kept by stopping the roll),
`accessible_if_rolling_stopped_usd`, `locked_until_maturity_usd` (needs an early sale),
`invested_accreted_usd` and `total_usd`.
