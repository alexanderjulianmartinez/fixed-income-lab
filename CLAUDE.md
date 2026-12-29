# CLAUDE.md

Guidance for AI assistants working in this repository. Read README.md first.

## What this is

Fixed Income Lab (v0.6, open-source release candidate) is a local Treasury, Cash, Fixed-Income Fund and Credit Market
Research Desk: official US
Treasury par yields (preferred) and FRED history kept as separate sources, manual cash rates with product roles and
balances, after-tax comparisons with visible formulas, a bond valuation engine and page, hypothetical Treasury bill
ladder and capital maturity research, a fund research desk (v0.4: bond ETF and money market fund watchlist,
performance, drawdowns, modeled Treasury strategies, duration scenarios, fund tax treatment), a credit market desk
(v0.5: ICE BofA OAS and effective yields and Moody's yields from FRED, sample statistics, as-of percentiles,
differentials, credit-cycle windows, a hypothetical expected-loss calculator, combined rate-and-spread scenarios,
credit vs Treasury fund comparisons), a study guide, a daily report and four versioned research exports
(`market_benchmarks.v1.json` v1.1, `capital_alternatives.v1.json` v1.0, `fund_research.v1.json` v1.0,
`credit_research.v1.json` v1.0). It is a single Python app with a
local SQLite database. It is not a trading system.

## Rules that are never relaxed

1. No brokerage, account or execution integrations. Never execute or stage financial transactions.
2. Real data only in the research database. Missing is missing: never zero, never forward-filled, never
   interpolated. Synthetic data lives only in temporary test databases (`tests/conftest.py`).
3. A CMT benchmark is never presented as an executable quote. In exports, `executable_quote` and
   `acquisition_eligible` stay `false`.
4. Keep conventions explicit. Never equate an APY, a 7-day SEC yield, a CMT yield and a discount yield
   without an explicit conversion labelled `exact`, `annualized_estimate` or `unsupported`.
5. Never assume a fund's state or local tax exemption. Unknown stays `unknown`: the Cash Desk computes it as fully
   taxable and flags it; the fund desk shows a range (exempt to fully taxable) and no point estimate.
6. The tax profile is `illustrative_unconfirmed` until the user says otherwise. Never infer tax rates from
   salary.
7. `Decimal` end to end. `decimals.D` refuses floats, and exports serialize decimals as strings. Floats
   appear only for chart rendering in `web/app.py`.
8. History is append-only. `cash_observations`, `cash_balances`, `observation_revisions` and the `fund_*` tables
   have triggers that reject UPDATE and DELETE.
9. Calculations live in `market/` and `research/`. The web layer formats only.
10. No buy or sell recommendations. Research observations are descriptive.
11. Sources stay separate: store per `(source, series_id, date)`, never overwrite one source with another,
    never fill a missing point from the other source, and expose differences rather than reconcile them.
12. Bonds in the valuation engine and study guide, and ladder strategies, are hypothetical. Never export them
    as opportunities; modeled strategies stay `executable: false`, `acquisition_eligible: false`, unranked.
    Never assume early sales at par, and never reserve capital for a bucket automatically.
13. Fund research (v0.4): never infer a fund characteristic (duration from a name, yield from a category, tax
    exemption from a fund type). Never add distributions to an issuer total-return series, never present price
    return as total return, never show pre-inception performance, and keep modeled strategies labelled and separate
    from observed performance. Do not bypass sites that refuse automated access; use manual observations with
    provenance. Funds are never ranked by yield and never exported as acquisition-eligible.
14. Never commit `.env`, `data/`, `reports/`, `exports/` or `config/*.local.toml`. Committed configuration stays
    generic (hypothetical capital, hypothetical `illustrative_unconfirmed` tax profile); personal values live only in
    the gitignored local files. Never commit personal financial details, names of the user's own providers or
    balances, or real third-party pages.
15. Credit (v0.5): ICE BofA data are licensed for internal use only and Moody's data may not be redistributed. Never
    commit real ICE or Moody's values. Test fixtures are synthetic, in FRED CSV layout, labelled synthetic. Generate
    the committed `docs/study-guide.md` with `study --omit-licensed`. Never invent or backfill ICE history beyond
    what FRED serves (about 3 years), and never delete stored credit observations. Keep OAS, nominal yield spreads,
    effective yields and total-return indexes distinct. OAS and yield spreads are canonical bps (source percent ×
    100). State every statistic's sample and label samples under 10 years as not a full credit cycle. No look-ahead
    in as-of statistics. Withhold cycle values a series does not cover, and never use yield changes as realized
    returns. Expected loss = PD × (1 − recovery) with user-assumed inputs only: never a fixed PD per rating, never a
    PD inferred from a spread, and the residual spread is never called expected profit. Spread duration is
    approximated by published duration only with a label. Do not retry or work around FRED refusals (403/429)
    beyond the normal scheduled refresh.

## Working here

```bash
uv sync
uv run pytest
uv run ruff check src tests scripts
uv run python scripts/write_schema.py   # after changing an export model (all schemas); bump schema_version
```

- Line width is 120.
- A change to a financial formula needs updated deterministic tests with independently derived values, plus
  README methodology updates.
- A change to an export contract needs the regenerated schema and its doc (`docs/market-benchmarks-export.md`,
  `docs/capital-alternatives-export.md`, `docs/fund-research-export.md`, `docs/credit-research-export.md`).
  Breaking changes mean v2.
- Methodology lives in `docs/methodology.md`, design in `docs/architecture.md`, source terms in
  `docs/data-sources.md`. Update them with the code.
- `uv run fixed-income-lab demo` builds the synthetic demo database (a separate, marked file). Screenshots and the
  committed `docs/study-guide.md` come from it, never from real data:
  `FIL_DB_PATH=data/demo/fixed_income_lab.sqlite uv run fixed-income-lab study --omit-licensed --out docs/study-guide.md`
  after `demo --end 2026-12-24`.
- This distribution has no automated fund-issuer adapter: issuer website terms restrict automated access. Do not add
  adapters for sources whose terms prohibit automated access; fund data come from manual observations and CSV imports.
- CI (`.github/workflows/ci.yml`) runs ruff, pytest, the schema-drift check and a demo smoke test; tests stay offline.
