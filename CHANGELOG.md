# Changelog

All notable changes are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may change behaviour).

## [0.6.0] — unreleased (initial open-source release)

Preparation for an open-source release. No new research features.

### Added
- `fixed-income-lab demo`: a synthetic, clearly marked demonstration database for exploring every page without
  downloading data. Download and export commands refuse to run against it.
- Layered configuration: gitignored `config/settings.local.toml` (merged over `settings.toml`) and
  `config/tax_profile.local.toml`; `config/settings.local.example.toml`.
- Configurable launchd label; scheduling documented as optional with a cron alternative.
- Web hardening: Host-header and Origin checks while bound to localhost, Markdown rendering without raw HTML,
  escaping of embedded chart JSON, a warning on non-local binds.
- Documentation: rewritten README, `docs/architecture.md`, `docs/methodology.md`, `docs/data-sources.md`, screenshot
  gallery, study-guide learning path, CONTRIBUTING, SECURITY, ROADMAP, issue and pull request templates.
- GitHub Actions CI: locked install, ruff, offline tests, schema-drift check and demo smoke test on Ubuntu and macOS.
- Package metadata, the Apache-2.0 license and a NOTICE with data and FRED API notices.

### Changed
- Committed defaults are generic: hypothetical $10,000 capital and a hypothetical tax profile.
- Fund-issuer web adapters and the `funds refresh` command are not part of the public distribution, because issuer
  website terms restrict automated access. Fund data come from manual observations and CSV imports.
- Test fixtures are synthetic, except a few rows of US Treasury par yields (a US government work).
- The committed study guide is generated from the demo database.
- `docs/capital-lab-export.md` is now `docs/market-benchmarks-export.md`; export docs describe generic downstream use.
- Generic capital-bucket templates and ladder examples.

### Fixed
- Monthly fund alignment no longer labels an incomplete final month with a future month-end date.
- 7-day SEC yield explanation now says "compounded weekly".
- Valuation page: the scenario column is labelled as a percentage of the base clean price.
- Study guide: the early-sale table compares sale and hold values with the same bill formula.
- The duration-only price estimate moved from the web layer into `valuation/bonds.py`.

## Earlier versions (private development)

- **0.5.0** — Credit market desk: ICE BofA OAS and effective yields and Moody's yields via FRED, sample statistics,
  as-of percentiles, differentials, credit-cycle windows, expected-loss calculator, combined scenarios,
  `credit_research.v1.json`.
- **0.4.0** — Fund research desk: bond ETF and money market fund watchlist, performance, drawdowns, modeled Treasury
  strategies, duration scenarios, fund tax treatment, `fund_research.v1.json`.
- **0.3.0** — Capital maturity and Treasury bill ladders, capital buckets, `capital_alternatives.v1.json`.
- **0.2.0** — Official Treasury par yields alongside FRED, source comparison, Cash Desk roles, bond valuation engine,
  study guide.
- **0.1.0** — Treasury and FRED backfill, manual cash rates, after-tax comparisons, daily report,
  `market_benchmarks.v1.json`.
