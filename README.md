# Fixed Income Lab

An open-source research toolkit for fixed-income markets: Treasury yields, bond valuation, cash management, fund
analytics and credit spreads. It runs locally, keeps official sources separate, uses exact decimal arithmetic, shows
every formula, and labels every number as observed, derived, hypothetical or modeled.

It is meant for software and data engineers, independent researchers, investors learning how fixed-income markets
work, and developers who want reusable, tested engines for their own financial research systems.

[![CI](https://github.com/alexanderjulianmartinez/fixed-income-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderjulianmartinez/fixed-income-lab/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Status: research software](https://img.shields.io/badge/status-research%20software-orange)

> **Research and education only.** Fixed Income Lab is not investment, tax or legal advice. It makes no buy or sell
> recommendations, connects to no financial account and executes no transactions. Treasury par (constant-maturity)
> yields are **benchmarks, not executable quotes**, and the bonds and strategies it values are **hypothetical**.

![Cash Desk: after-tax comparison with visible formulas (synthetic demo data)](docs/images/cash.png)

## Why this project exists

Most yield comparisons online put a bank APY, a 7-day SEC yield, a constant-maturity Treasury yield and a T-bill
discount rate side by side as if they were the same kind of number. They are not. Free data sources disagree on dates,
fund pages mix price return with total return, and credit-spread "averages" rarely say which sample they come from.

Fixed Income Lab is an attempt to do the plain version carefully:

- **Conventions are explicit.** An APY, a 7-day SEC yield, a CMT yield and a discount yield are never equated without
  a visible conversion labelled `exact`, `annualized_estimate` or `unsupported`.
- **Missing is missing.** Absent data is never stored as zero, forward-filled or interpolated.
- **Sources stay separate.** Official Treasury and FRED series are stored side by side, and their differences are
  shown, not reconciled.
- **Statistics state their sample.** Every percentile, z-score and drawdown names its dates and observation count, and
  samples under ten years are labelled as not covering a full credit cycle.
- **Everything is reproducible.** Calculations use `Decimal` end to end and are covered by deterministic tests with
  independently derived values.
- **Built to be extended.** Data adapters, calculation engines, the web layer and versioned JSON exports are separate
  modules, so you can add a source or reuse an engine without touching the rest.

## What you can do with it

| Area | What it does |
|---|---|
| **Treasury market** | Full-history backfill of official US Treasury par yield curves (nominal 1990–, real 2003–) and FRED H.15 series; curves, 10Y–2Y and 10Y–3M spreads, breakeven proxies; source comparison; freshness. |
| **Cash Desk** | Record published cash rates by hand (savings, money market funds, sweeps) with provenance; normalize each yield convention to an effective annual yield; after-tax comparison against Treasury benchmarks with every formula shown; break-even yields. |
| **Bond valuation** | Price ↔ yield, accrued interest, Macaulay and modified duration, DV01, convexity, cash-flow tables and parallel-shift scenarios for hypothetical fixed-coupon bonds. |
| **Capital maturity and bill ladders** | Model cash vs single-maturity bills vs equal-weight and custom bill ladders over a horizon: rolling or held to maturity, reinvestment scenarios, three tax/compounding conventions, matching against dated capital needs. Strategies are compared, never ranked. |
| **Fund research** | A configurable watchlist of bond ETFs and money market funds: published yields with their conventions, observed total return vs price return, volatility, drawdowns, aligned comparisons with modeled constant-maturity Treasury strategies, duration scenarios, and tax treatment that shows a range when a fund's disclosure is missing. |
| **Credit market** | ICE BofA option-adjusted spreads and effective yields and Moody's Aaa/Baa yields via FRED; changes, sample statistics, as-of percentiles without look-ahead, same-date differentials, historical credit-cycle windows, a hypothetical expected-loss calculator and combined rate-and-spread scenarios. |
| **Study guide** | A 43-section guide to bond, bill, fund and credit concepts in which every number is computed by the code, organized as a [learning path](docs/study-guide.md). |
| **Reports and exports** | A daily Markdown/JSON report and four versioned JSON exports with committed JSON Schemas, for use in your own notebooks or tools. |

## Screenshots

All screenshots use the **synthetic demo database** (see below): every value in them is invented.

| | |
|---|---|
| ![Overview](docs/images/overview.png) Treasury overview: curves, spreads, sources | ![Capital maturity](docs/images/ladders.png) Hypothetical cash vs Treasury bill ladders |
| ![Fund detail](docs/images/fund-detail.png) Fund characteristics with provenance, total return, drawdowns | ![Credit](docs/images/credit.png) Credit spreads with sample statistics |

More in the [screenshot gallery](docs/screenshots.md).

## Quick start

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/). Developed on macOS; CI runs on Ubuntu and macOS.
Nothing is platform-specific except the optional launchd scheduler.

```bash
git clone https://github.com/alexanderjulianmartinez/fixed-income-lab.git
cd fixed-income-lab
uv sync --frozen
uv run pytest -q          # deterministic tests, no network
```

### Explore with synthetic data (no downloads)

```bash
uv run fixed-income-lab demo                     # builds data/demo/fixed_income_lab.sqlite in a few seconds
FIL_DB_PATH=data/demo/fixed_income_lab.sqlite uv run fixed-income-lab web
# open http://127.0.0.1:8780
```

The demo database is a separate file, marked as synthetic: every page shows a banner, and commands that download data
or write exports refuse to run against it.

### Use real public data

```bash
cp .env.example .env                              # optional: add a free FRED API key (recommended)
uv run fixed-income-lab init
uv run fixed-income-lab backfill --source treasury   # official Treasury curves, a few seconds
uv run fixed-income-lab backfill                  # adds FRED history (paced, one series per request)
uv run fixed-income-lab coverage
uv run fixed-income-lab web
```

Then, as you need them:

```bash
uv run fixed-income-lab cash add                  # record a published cash rate (interactive)
uv run fixed-income-lab cash compare
uv run fixed-income-lab ladder --examples --apy 4.0
uv run fixed-income-lab credit backfill           # ICE BofA and Moody's series from FRED (licensed: local use only)
uv run fixed-income-lab credit show
uv run fixed-income-lab study                     # study guide computed from your database
uv run fixed-income-lab daily                     # refresh → derive → compare → report → exports
```

Run `uv run fixed-income-lab --help` (and `… <command> --help`) for every command and option.

### Configuration

| File | Purpose |
|---|---|
| `config/settings.toml` | Paths, freshness rules, Cash Desk benchmarks, ladder defaults, credit windows and scenarios, web port, schedule. Generic defaults: hypothetical capital of $10,000. |
| `config/settings.local.toml` | Your own values, merged key by key over `settings.toml`. Gitignored. Start from `config/settings.local.example.toml`. |
| `config/tax_profile.toml` | A **hypothetical** example profile (24% federal, 5% state, no local tax), marked `illustrative_unconfirmed`. |
| `config/tax_profile.local.toml` | Your own marginal rates; used instead of `tax_profile.toml` when present. Gitignored. |
| `config/funds.toml` | The fund research watchlist (not a portfolio). |
| `.env` | `FRED_API_KEY`, `FIL_DB_PATH`, `FIL_WEB_PORT`. Gitignored. |

Tax rates are never inferred: enter your own marginal rates and set `status = "user_confirmed"` yourself.

Scheduling is optional. On macOS, `fixed-income-lab schedule install` registers a weekday launchd job for `daily`. On
other systems, use cron, for example `0 19 * * 1-5 cd /path/to/fixed-income-lab && uv run fixed-income-lab daily`.

## Data sources and licensing

The repository contains **code, not data**. Your database is built locally from the providers and stays out of
version control.

| Source | Used for | Terms in brief |
|---|---|---|
| [US Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/) | Par yield curves | US government work; cite the source |
| [FRED](https://fred.stlouisfed.org/) (Treasury/TIPS H.15 series) | Long yield history | Public domain; cite FRED and the source |
| FRED (ICE BofA indices) | Credit spreads and yields | **Internal use only**: do not publish or redistribute |
| FRED (Moody's yields) | Long-history credit yields | **May not be reproduced or redistributed** |
| Manual entry and CSV import | Cash rates, money market fund yields, fund characteristics, fund prices and distributions | Your own records, with source and verification status; respect the terms of wherever you read them |

Read [docs/data-sources.md](docs/data-sources.md) before enabling any source or sharing anything derived from one. The
software license does not grant rights in third-party data.

This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.

## How it works

```mermaid
flowchart LR
  T[US Treasury CSV] --> I[sources/ adapters]
  F[FRED API / CSV] --> I
  M[Manual entry & CSV import] --> S
  I --> S[(SQLite<br/>append-only history)]
  S --> C[market/ & research/<br/>Decimal calculations]
  C --> W[web/ FastAPI pages]
  C --> R[reports/ daily report]
  C --> E[exports/ versioned JSON + schemas]
  C --> G[study guide]
```

Calculations live in `market/`, `research/` and `valuation/`; the web layer only formats. See
[docs/architecture.md](docs/architecture.md) for the design and [docs/methodology.md](docs/methodology.md) for every
formula, convention and limitation.

## Methodology highlights

- **Yield conventions.** APY is used as published; a 7-day SEC yield is compounded weekly (`(1 + y·7/365)^(365/7) − 1`,
  an estimate); a 30-day SEC yield and CMT/par yields are compounded semiannually; bill prices follow Treasury's
  investment-rate formulas. Each conversion carries its comparability label.
- **Taxes.** Treasury interest is exempt from state and local tax; bank interest is not; a money market fund's
  exemption is applied only to its published share of US-obligation income. Unknown exemptions are treated as fully
  taxable on the Cash Desk and shown as a range on the fund desk.
- **Bond mathematics.** Street-convention pricing with fractional periods, closed-form checks for par, premium and
  discount bonds, Macaulay and modified duration, DV01 (numerical and analytic) and convexity, all cross-checked in tests.
- **Fund performance.** Total return comes either from an issuer-published total-return series or is built from a
  price series and per-share distributions reinvested at the ex-date. Price return is never presented as total return,
  distributions are never added to an issuer series, and no pre-inception performance is shown.
- **Credit.** OAS, nominal yield spreads, effective yields and total-return indexes are kept distinct. As-of
  percentiles use only data up to each date. Expected loss is `PD × (1 − recovery)` with user-supplied inputs; no
  default probability is assigned to a rating or inferred from a spread, and the residual spread is never called
  expected profit.

## Limitations

- Par/CMT yields are benchmarks: real bills and notes trade at different prices, and the ladder model uses them as
  modeled investment rates.
- ICE BofA history on FRED covers only the latest ~3 years, so credit statistics on those series do not cover a full
  cycle; Moody's yields provide the long history.
- There is no automated fund data source: fund characteristics, prices and distributions are entered by hand or
  imported from CSV. Month-end series understate intra-month drawdowns and volatility.
- The tax model is simplified (marginal rates, no AMT, no phase-outs, no state-specific fund rules beyond published
  shares).
- Single-user, local-only: there is no authentication. Do not expose the web app to a network.

## Project structure

```text
src/fixed_income_lab/
  sources/     data adapters (US Treasury, FRED)
  storage/     SQLite schema with append-only triggers
  market/      benchmarks, derived spreads, freshness, credit series
  research/    cash comparison, taxes, ladders, buckets, funds, credit statistics, study guide
  valuation/   bond pricing engine
  reports/     daily report
  exports/     versioned JSON exports (Pydantic models)
  web/         FastAPI + Jinja2 + Plotly pages
  demo.py      synthetic demonstration database
  cli.py       Typer command-line interface
config/        settings, tax profile, fund watchlist
schemas/       committed JSON Schemas for the exports
tests/         deterministic tests and fixtures (public-domain excerpts and synthetic data)
docs/          methodology, architecture, data sources, export contracts, study guide
```

## Testing

```bash
uv run pytest -q
uv run ruff check src tests scripts
uv run python scripts/write_schema.py && git diff --exit-code schemas/   # export schemas match the models
```

The suite runs offline. It uses a few verbatim US Treasury rows (a US government work) and synthetic fixtures in the
layouts of FRED and other third-party responses. Financial formulas are tested against independently derived
values. CI runs the same steps on Ubuntu and macOS.

## Exports

| File | Contract |
|---|---|
| `exports/market_benchmarks.v1.json` | [Treasury benchmarks and cash comparisons](docs/market-benchmarks-export.md) |
| `exports/capital_alternatives.v1.json` | [Modeled cash vs bill-ladder alternatives](docs/capital-alternatives-export.md) |
| `exports/fund_research.v1.json` | [Fund research](docs/fund-research-export.md) |
| `exports/credit_research.v1.json` | [Credit research](docs/credit-research-export.md) (contains licensed data: local use only) |

Every export is validated against its committed JSON Schema, serializes decimals as strings, and marks benchmarks as
`executable_quote: false` and `acquisition_eligible: false`.

## Roadmap

See [ROADMAP.md](ROADMAP.md). The near-term focus is reliability, documentation and test coverage rather than new
data sources.

## Contributing

Issues and pull requests are welcome, especially calculation discrepancies with a worked example. See
[CONTRIBUTING.md](CONTRIBUTING.md) and the [security policy](SECURITY.md).

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). The license covers this
repository's code and documentation only. It grants no rights in data from FRED, ICE Data Indices, Moody's, the US
Treasury, fund issuers or any other third party.

## Disclaimer

Fixed Income Lab is provided "as is", without warranty of any kind. It is research and educational software. Nothing
in it is investment, tax, accounting or legal advice, an offer, or a recommendation to buy or sell any security.
Values may be wrong, stale or incomplete. Verify anything important against the original source and consult a
qualified professional before making financial decisions.
