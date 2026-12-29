# Test fixtures

Fixtures are used only by the parser tests and live only in temporary test databases. None of them is ever written to
a research database. See [docs/data-sources.md](../../docs/data-sources.md) for the licensing position of each source.

## Public-domain US government data (verbatim excerpts)

- `treasury_nominal_excerpt.csv`: rows copied from the official Daily Treasury Par Yield Curve Rates CSV
  (`daily-treasury-rates.csv/all/all?type=daily_treasury_yield_curve`): three recent days and 2018-10-12 … 2018-10-17,
  where the 2 Mo column starts (blank cells before 2018-10-16, and no 4 Mo values until 2022-10-19).
- `treasury_real_excerpt.csv`: rows from the Daily Treasury Par Real Yield Curve Rates CSV: two recent days and
  2004-07-26, where the 20 YR and 30 YR cells are blank.

Owner: US Department of the Treasury. Basis for redistribution: works of the US federal government are not subject to
copyright in the United States (17 U.S.C. § 105). Treasury's site policies state no additional reuse terms (checked
December 2026). Source: US Department of the Treasury, Daily Treasury Par Yield Curve Rates.

## SYNTHETIC FRED response layouts

- `fred_csv_layout_synthetic.csv`: FRED graph-CSV layout (`observation_date,<SERIES>`) with **invented** values,
  including an empty value on 2026-11-26 that must be kept as missing.
- `fred_api_layout_synthetic.json`: a FRED API `series/observations` response in the documented shape with
  **invented** values ("." = missing).

Real FRED values are not used: FRED tags its H.15 series "Public Domain: Citation Requested" but also shows a generic
"data in this graph are copyrighted" notice, so the tests rely on invented values in FRED's layouts.

## SYNTHETIC fund snapshots

`synthetic_fund_snapshots.json` holds invented fund data (names such as "Synthetic Fixture Intermediate Treasury Fund",
placeholder `XS000...` identifiers, characteristics, breakdowns, distributions, a month-end total-return index and a
price series with an unadjusted 2-for-1 split) for five watchlist tickers. The tests store it through the generic
`funds.store_snapshot` interface. It contains no issuer data.

## Generated in code

Everything generated in `tests/conftest.py` and inside the test modules (Treasury curves, fund series, credit series in
FRED CSV layout) is SYNTHETIC test data that exists only in temporary test databases.
