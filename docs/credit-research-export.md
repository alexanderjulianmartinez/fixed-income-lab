# Credit research export (v1.0)

`exports/credit_research.v1.json` is written by `fixed-income-lab daily` and `fixed-income-lab export` (v0.5). It is
validated against `schemas/credit_research.v1.schema.json` before it is written atomically. It is a separate contract:
`market_benchmarks.v1.json` (v1.1), `capital_alternatives.v1.json` (v1.0) and `fund_research.v1.json` (v1.0) are
unchanged.

It describes credit market data for the user's own research. Nothing in it is a quote, an offer, an opportunity or a
recommendation: `research_only` is `true`, `executable` is `false` and `acquisition_eligible` is `false`, all fixed by
the schema.

**Licensing.** The file contains ICE BofA index data ("internal use only"; no publication or redistribution to third
parties) and Moody's data (no reproduction or redistribution), retrieved from FRED. It lives in the gitignored
`exports/` directory and must not be published or shared. `licensing_notice` and each benchmark's `licensing` field
repeat this.

## Conventions

- Decimal values are JSON strings (for example `"371.00"`), never floats. `null` means missing: never zero, never
  filled.
- `unit` is the canonical unit. OAS and nominal yield spreads are in `bps`: FRED publishes them in percent and the lab
  multiplies by 100 (`unit_conversion` says so, and `source_unit` gives the published unit). Yields are in `percent`,
  total-return indexes in `index` points. Differentials are in `bps`.
- `metric` keeps the measures distinct: `oas` (option-adjusted spread over the Treasury spot curve), `yield_spread`
  (a nominal difference between two yields, such as Moody's Baa − 10Y Treasury), `effective_yield`, `yield` (Moody's
  seasoned yields, 20+-year bonds) and `total_return_index`, plus `differential` for same-date differences between
  two stored series.
- Changes are over a number of observations (1, 5, 21, 63), each with its prior date and value. Changes in
  percent-unit series are in percentage points.
- `statistics` states its own sample (`sample_start`, `sample_end`, `observation_count`, `sample_years`).
  `short_sample: true` (under 10 years) means the sample does not span a full credit cycle: all ICE BofA series are
  short because FRED serves only about 3 years of them. `latest_percentile` is the share of the sample at or below the
  latest value (0–100). `latest_zscore` is (latest − mean) ÷ sample standard deviation.

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | `"1.0"` | Contract version. Breaking changes mean `credit_research.v2.json`. |
| `source_lab` | `"fixed_income_lab"` | Producer. |
| `generated_at` | datetime | When the file was produced (UTC). |
| `as_of_date` | date | The research date (local timezone). |
| `research_only` / `executable` / `acquisition_eligible` | `true` / `false` / `false` | Fixed. |
| `licensing_notice` | string | Licensing terms (see above). |
| `observed` | object | `benchmarks` (every registered credit series) and `differentials` (HY − IG OAS, BBB − AAA OAS, CCC − BB OAS, Moody's Baa − Aaa). |
| `observations` | list | Descriptive research observations: `kind`, `subject`, `title`, `detail`, `supporting`, `observation_dates`, `methodology`, `window`, `provenance`, `limitations`. Not signals. |
| `hypothetical` | object | Calculations from assumptions, kept apart from observed data (below). |
| `limitations` | list of strings | Coverage, licensing and methodological limits. |
| `warnings` | list of strings | Series with no stored data, and short samples. |

## `observed.benchmarks[]` and `observed.differentials[]`

`id`, `label`, `metric`, `metric_label`, `segment` and `segment_label` (for example `ig_corporate`, `bbb`, `ccc`),
`credit_grade` (`investment_grade`, `high_yield` or null), `provider` (ICE Data Indices, Moody's, FRED-derived, or
"derived" for differentials), `unit`, `source_unit`, `unit_conversion`, `frequency`, `source_definition` (the FRED
series page, or the two components), `licensing`, `latest_value`, `latest_date`, `changes[]`, `statistics` (or null if
fewer than two observations), `freshness` (`status` current/stale/missing/unavailable, `latest_observation_date`,
`business_days_elapsed`, `detail`), `availability`, `missing_rows` (dates FRED published without a value) and
`revisions` (values FRED has changed since first stored).

## `hypothetical`

- `credit_premium_example`: `spread_bps` (the observed HY OAS, cited in `spread_source`), `default_probability_pct`
  and `recovery_pct` (user assumptions from `[credit]`, `assumption_basis: "user_assumption"`),
  `loss_given_default_pct`, `expected_loss_bps` = PD × (100 − recovery), `residual_spread_bps` = spread − expected
  loss, `breakeven_default_probability_pct` = spread ÷ (1 − recovery), `formula` and `interpretation`. The residual
  is not expected profit. No default probability is tied to a rating or inferred from a spread. `null` if no HY OAS
  is stored.
- `scenarios[]`: each `[[credit.scenarios]]` preset with `government_yield_change_bps`, `ig_spread_change_bps`,
  `hy_spread_change_bps` and, per fund in `[credit] scenario_funds`, `rate_duration_years` and `rate_duration_type`
  (published), `spread_duration_years` (the published duration used as a labelled approximation, IG and HY funds
  only), `spread_basis`, `rate_effect_pct`, `spread_effect_pct` and `total_pct`. `total_pct` is null when spread
  sensitivity is not estimated (aggregate or municipal funds) or no duration is published. The estimated price
  change is −rate duration × Δgov − spread duration × Δspread (decimal changes), first order and price only.
- `scenario_method`: the method and its limits as text.

## Validation

```bash
uv run python scripts/write_schema.py      # regenerate all schemas after a model change
uv run pytest tests/test_credit.py          # includes schema validation and the committed-schema check
```
