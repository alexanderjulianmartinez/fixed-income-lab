# Architecture

Fixed Income Lab is a single Python package with a local SQLite database, a Typer command-line interface and a
FastAPI web application. Everything runs on your machine. There is no server component, no account and no cloud
service.

## Overview

```mermaid
flowchart TB
  subgraph Sources["Data acquisition (sources/)"]
    TSY[treasury.py<br/>official par yield CSVs]
    FRED[fred.py<br/>FRED API or fredgraph.csv]
  end
  MAN[Manual entry<br/>cash add · funds observe · CSV imports]
  DEMO[demo.py<br/>synthetic database, separate file]

  subgraph Storage["Storage (storage/db.py)"]
    DB[(SQLite<br/>append-only history,<br/>revisions, ingestion runs)]
  end

  subgraph Calc["Calculations (market/, research/, valuation/)"]
    MK[market/<br/>benchmarks · curves · freshness · credit series]
    RS[research/<br/>conventions · taxes · cash · ladders · funds · credit · study]
    VL[valuation/bonds.py<br/>price · yield · duration · DV01 · convexity]
  end

  subgraph Out["Presentation and outputs"]
    WEB[web/app.py<br/>FastAPI + Jinja2 + Plotly]
    CLI[cli.py<br/>Typer]
    REP[reports/daily.py<br/>Markdown + JSON]
    EXP[exports/<br/>versioned JSON, Pydantic models]
    SCH[schemas/<br/>committed JSON Schemas]
  end

  TSY --> DB
  FRED --> DB
  MAN --> DB
  DEMO --> DB
  DB --> MK --> RS
  VL --> RS
  RS --> WEB
  RS --> CLI
  RS --> REP
  RS --> EXP
  EXP -. validated against .-> SCH
```

## Layers and rules

| Layer | Package | Responsibility | Rule |
|---|---|---|---|
| Acquisition | `sources/` | Fetch and parse one provider's response into typed observations | One request per series, paced; honest User-Agent; a refusal (403/429) is recorded, never retried in a loop; no scraping of sites that refuse automated access |
| Storage | `storage/` | Schema, migrations, append-only triggers, atomic file writes | History is never deleted; a changed source value is written to a revisions table first |
| Market data | `market/` | Series registry, ingestion, source preference, curves, derived spreads, freshness, credit series | Sources stay separate: stored per `(source, series_id, date)`; one never fills or overwrites the other |
| Research | `research/` | Conventions, taxes, Cash Desk, ladders, buckets, fund performance and tax, credit statistics, scenarios, the study guide | Every function returns its formula text and labels with its value |
| Valuation | `valuation/` | Fixed-coupon bond mathematics | Hypothetical bonds only |
| Presentation | `web/`, `cli.py`, `reports/` | Formatting | No calculations: the web layer formats values computed elsewhere |
| Contracts | `exports/`, `schemas/` | Versioned JSON exports | Pydantic models generate the committed schemas; a test fails on drift; breaking changes mean v2 |

## Numbers

- `decimals.D()` builds every `Decimal` and refuses floats, so binary floating point never enters a calculation.
  Floats appear only when values are handed to Plotly for charts.
- Exports serialize decimals as strings. `null` means missing.
- Rates are stored in percent as published; spreads are canonical basis points (FRED percent × 100).

## Database

SQLite at `data/fixed_income_lab.sqlite` (configurable with `FIL_DB_PATH`). Main tables:

| Table | Contents | Mutability |
|---|---|---|
| `series`, `credit_series` | Registry of series: source, units, convention, availability | Updated in place (metadata) |
| `observations`, `credit_observations` | One row per `(source, series, date)`: value or `missing`, request URL, ingestion time | Revisions are recorded in `observation_revisions` / `credit_revisions` before an update; deletes are rejected for credit observations |
| `observation_revisions`, `credit_revisions` | Every changed source value | Append-only (triggers) |
| `ingestion_runs` | Each fetch: series, status, counts, error | Insert-only by convention |
| `cash_observations`, `cash_balances` | Manually recorded rates and balances with provenance and verification status | Append-only (triggers) |
| `cash_products`, `capital_buckets` | Product roles and liquidity needs; user-defined capital needs | Editable configuration |
| `fund_observations`, `fund_breakdowns`, `fund_prices`, `fund_distributions`, `fund_return_index`, `fund_conflicts` | Fund characteristics and series with source, as-of date and verification | Append-only (triggers) |
| `demo_dataset` | Present only in the synthetic demo database | Marks the file as synthetic |

## Configuration

`config.load_settings()` reads `config/settings.toml`, deep-merges `config/settings.local.toml` when present, and
applies environment overrides (`FIL_ROOT`, `FIL_DB_PATH`, `FIL_WEB_PORT`, `FRED_API_KEY`, read from the environment or
a minimal `.env` loader that never overrides the real environment). The tax profile comes from
`config/tax_profile.local.toml` if present, otherwise the hypothetical `config/tax_profile.toml`. Local files are
gitignored.

## Daily pipeline

`fixed-income-lab daily` runs: refresh Treasury and FRED series (incremental, with a revision lookback) → refresh
credit series → build the research context from stored data (derived
benchmarks, freshness, Cash Desk comparison, capital maturity model, fund and credit research) → daily report →
exports. Each step records failures and carries on; a failed
series never stops the run, and nothing is retried immediately.

## Web application

`fixed-income-lab web` starts Uvicorn on `127.0.0.1:8780`. Pages: Overview, Cash Desk, Capital Maturity, Funds (list,
detail, compare), Credit (overview, cycles, tools), Valuation, Research (reports and exports). The POST routes
record manual cash rates, balances and product roles, capital buckets and fund observations in the local database.

The app has **no authentication** and is meant for localhost only. It enforces this with:

- a Host-header check while bound to a local address (blocks DNS-rebinding),
- an Origin check on non-GET requests (blocks cross-site form posts),
- Markdown rendering that drops raw HTML and unsafe link schemes,
- escaping of `</` inside embedded chart JSON,
- whitelisted report and export file routes.

Binding to a non-local address prints a warning. Do not expose the app to a network.

## Synthetic demo database

`fixed-income-lab demo` writes a separate SQLite file (default `data/demo/fixed_income_lab.sqlite`) with deterministic
invented data: Treasury curves from random walks, credit spreads with stress episodes (ICE-like series limited to the
latest three years, as on FRED), twelve demo funds with monthly total-return indexes, and a few demo cash products.
The file carries a `demo_dataset` marker. The web app then shows a banner on every page, `study` prefixes a notice,
and commands that download data or write exports refuse to run (exit code 2). The demo builder refuses to overwrite
the configured research database.

## Testing

Tests use temporary databases built in `tests/conftest.py`, a fixed test tax profile, short verbatim
US Treasury excerpts (a US government work) and synthetic fixtures for FRED responses, fund data and licensed series.
Network access is never needed. CI (`.github/workflows/ci.yml`) runs ruff, pytest, the schema-drift check and a demo
smoke test on Ubuntu and macOS.

## Extending

- **New data source:** add an adapter in `sources/` that returns typed observations with provenance, register its
  series in `market/series.py` (or the credit or fund registry), and add parser tests on a small fixture you are
  allowed to commit. Check the provider's terms first and document them in `docs/data-sources.md`.
- **New calculation:** implement it in `research/` or `valuation/` with `Decimal` inputs and a formula string, test it
  against independently derived values, and document it in `docs/methodology.md`.
- **Export change:** update the Pydantic model, bump `schema_version`, run `scripts/write_schema.py`, and update the
  export's doc. Breaking changes need a new major version file.
