"""Regenerate the committed JSON Schemas for the versioned research export contracts."""

import json
from pathlib import Path

from fixed_income_lab.exports import capital_alternatives, credit_research, fund_research, market_benchmarks

for module in (market_benchmarks, capital_alternatives, fund_research, credit_research):
    path = Path(__file__).resolve().parents[1] / "schemas" / module.SCHEMA_FILENAME
    path.write_text(json.dumps(module.json_schema(), indent=2) + "\n")
    print(path)
