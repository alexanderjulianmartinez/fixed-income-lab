## Summary

<!-- What does this change and why? Link the issue if there is one. -->

## Checklist

- [ ] Tests pass offline: `uv run pytest -q`
- [ ] Lint passes: `uv run ruff check src tests scripts`
- [ ] Financial formula changed? Deterministic tests with independently derived values, plus `docs/methodology.md`
- [ ] Export contract changed? `schema_version` bumped, `scripts/write_schema.py` run, export doc updated
- [ ] No `data/`, `reports/`, `exports/`, `.env`, `config/*.local.toml` or licensed third-party values included
- [ ] No recommendations, rankings by yield, trading or account integrations
- [ ] Missing data stays missing (no zero, forward-fill or interpolation)

## Example

<!-- For a calculation change: inputs, value before, value after, and how the expected value was derived. -->
