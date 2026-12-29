# Contributing

Thank you for your interest. Fixed Income Lab values correctness and clarity over features, so the most useful
contributions are often small: a calculation discrepancy with a worked example, a clearer explanation, a missing test.

## Before you start

- Read the [README](README.md), [architecture](docs/architecture.md), [methodology](docs/methodology.md) and
  [data sources](docs/data-sources.md).
- For anything larger than a fix, open an issue first so we can agree on scope.

## Development setup

```bash
uv sync --frozen
uv run pytest -q
uv run ruff check src tests scripts
uv run fixed-income-lab demo     # synthetic data for trying changes in the web app
```

Line width is 120. Tests must pass offline.

## Ground rules

These are design commitments, not style preferences. Pull requests that break them will not be merged.

1. **No trading or account integrations.** No brokerage, bank or execution connections, no order staging, no stored
   credentials beyond public-data API keys.
2. **No recommendations.** Output is descriptive research. Do not add rankings by yield, "buy"/"sell" signals or
   language that implies one.
3. **Missing is missing.** Never store missing data as zero, forward-fill or interpolate it, or fill one source from
   another.
4. **Explicit conventions.** Never compare an APY, a 7-day SEC yield, a CMT yield and a discount yield without a
   labelled conversion (`exact`, `annualized_estimate` or `unsupported`).
5. **`Decimal` end to end.** `decimals.D` refuses floats. Floats appear only for chart rendering.
6. **Calculations live in `market/`, `research/` and `valuation/`.** The web layer formats only.
7. **Append-only history.** Do not add UPDATE or DELETE paths for observation tables.
8. **Respect data terms.** Do not add scrapers for sites that refuse automated access, do not bypass rate limits or
   bot protection, and never commit third-party data you may not redistribute (ICE BofA and Moody's values in
   particular). Test fixtures for licensed or proprietary layouts must be synthetic and labelled as such.
9. **Never infer what a source does not say:** no duration from a fund name, no tax exemption from a fund type, no
   default probability from a rating or spread.

## Changing a financial formula

- Add or update deterministic tests whose expected values are derived independently (by hand, a closed form, or a
  published worked example), not by running the code being tested.
- Update `docs/methodology.md`.
- Say in the pull request what changed and why, with a before/after example.

## Changing an export contract

Update the Pydantic model, bump `schema_version`, run `uv run python scripts/write_schema.py`, commit the regenerated
schema and update the export's doc in `docs/`. Breaking changes require a new major version (`*.v2.json`).

## Pull requests

- Keep them focused; avoid unrelated refactoring.
- Include tests and documentation updates.
- Do not include `data/`, `reports/`, `exports/`, `.env` or `config/*.local.toml`.
- CI must pass (ruff, pytest, schema check, demo smoke test).

By contributing you agree that your contribution is licensed under the project's license (see [LICENSE](LICENSE)).
