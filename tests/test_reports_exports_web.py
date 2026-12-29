"""Reports, market benchmarks export contract, and web smoke tests (synthetic test database)."""

import json
from pathlib import Path

import jsonschema
from conftest import LAST_DAY, NOW, REPO
from fastapi.testclient import TestClient

from fixed_income_lab.exports import market_benchmarks as mb
from fixed_income_lab.reports.daily import build_context, list_reports, render_markdown, report_dict, write_report
from fixed_income_lab.research import cash as cash_mod


def _add_cash(conn):
    cash_mod.add_observation(conn, cash_mod.CashObservationIn(
        provider="Synthetic Bank", product_name="Test Savings", category="high_yield_savings",
        published_yield="3.00", yield_convention="bank_apy", observation_date=LAST_DAY.isoformat(),
        source_reference="test fixture"))


def test_report_generated_from_stored_observations(seeded, settings):
    _add_cash(seeded)
    ctx = build_context(seeded, settings, now=NOW)
    rep = report_dict(ctx)
    assert rep["as_of_observation_date"] == LAST_DAY.isoformat()
    assert rep["generated_at"] == "2026-12-16T23:00:00Z"
    assert set(rep["data_quality"]["missing_series"]) == {"DGS2MO", "DGS4MO"}
    assert rep["data_quality"]["stale_series"] == []
    adv = [o for o in rep["research_observations"] if o["check_id"].startswith("treasury_after_tax_advantage:")]
    assert adv and adv[0]["triggered"]  # synthetic 3M benchmark far above a 3.00% APY after tax
    for o in rep["research_observations"]:
        assert o["limitations"] and o["methodology"] and o["detected_at"]
    md = render_markdown(rep)
    assert "## Market summary" in md and "## Data quality" in md and "not executable" in md
    assert "buy" not in md.lower().replace("buy or sell", "")

    md_path, js_path = write_report(ctx, settings)
    write_report(build_context(seeded, settings, now=NOW), settings)  # regenerate: no duplicates
    assert list_reports(settings) == [LAST_DAY.isoformat()]
    assert json.loads(js_path.read_text())["schema_version"] == "1.4" and md_path.exists()
    dq = rep["data_quality"]
    assert {x["source"] for x in dq["sources"]} == {"US_TREASURY", "FRED"}
    assert dq["source_comparison"]["differing_observations"] == 0
    assert "US Treasury" in md and "Source" in md


def test_export_contract(seeded, settings):
    _add_cash(seeded)
    ctx = build_context(seeded, settings, now=NOW)
    path = mb.write_export(ctx, settings.exports_dir)
    assert path.name == "market_benchmarks.v1.json"
    assert [p.name for p in settings.exports_dir.iterdir()] == [path.name]  # atomic: no temp leftovers
    data = json.loads(path.read_text())
    jsonschema.validate(data, mb.json_schema())
    assert data["schema_version"] == "1.1" and data["source_lab"] == "fixed_income_lab" and data["currency"] == "USD"
    # backward compatible: still one entry per benchmark id, same v1 fields
    ids = [b["benchmark_id"] for b in data["benchmarks"]]
    assert len(ids) == len(set(ids))
    bm = {b["benchmark_id"]: b for b in data["benchmarks"]}
    m3 = bm["us_treasury_3m"]
    assert m3["source"] == "US_TREASURY" and m3["source_series"] == "TSY_3M" and m3["unit"] == "annualized_percent"
    assert isinstance(m3["value"], str)  # exact decimal string
    assert m3["observation_date"] == LAST_DAY.isoformat() != data["generated_at"][:10]
    assert [a["source_series"] for a in m3["alternate_sources"]] == ["DGS3MO"]
    m2 = bm["us_treasury_2m"]  # official Treasury publishes the 2-month; FRED does not
    assert m2["source_series"] == "TSY_2M" and m2["value"] is not None
    assert m2["alternate_sources"][0]["data_quality"] == "unavailable"
    assert all(b["executable_quote"] is False and b["acquisition_eligible"] is False for b in data["benchmarks"])
    assert {s["source"] for s in data["data_quality"]["sources"]} == {"US_TREASURY", "FRED"}
    assert data["cash_comparison_context"]["capital_is_hypothetical"] is True
    assert data["cash_comparison_context"]["recorded_personal_balance_usd"] is None
    assert "valuation" not in json.dumps(data).lower()  # hypothetical bond valuations are never exported
    assert all(b["value_type"] == "observed" for b in data["benchmarks"])
    der = {d["benchmark_id"]: d for d in data["derived_benchmarks"]}
    assert der["us_treasury_10y_2y_spread"]["unit"] == "basis_points"
    assert der["us_treasury_10y_2y_spread"]["value_type"] == "calculated"
    assert der["us_breakeven_proxy_10y"]["kind"] == "breakeven_inflation_proxy"
    assert all(c["acquisition_eligible"] is False for c in data["cash_comparisons"])
    assert any("illustrative" in w for w in data["warnings"])


def test_committed_schema_matches_model():
    committed = json.loads((REPO / "schemas" / mb.SCHEMA_FILENAME).read_text())
    assert committed == mb.json_schema(), "regenerate schemas/ with `uv run python scripts/write_schema.py`"


def test_web_pages_render(seeded, settings):
    from fixed_income_lab.web.app import app

    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200 and "Nominal Treasury par yield curve" in r.text and "unavailable" in r.text
    assert "Sources &amp; data freshness" in r.text
    assert client.get("/?compare=2026-10-01").status_code == 200
    r = client.post("/cash", data={
        "provider": "Synthetic Bank", "product_name": "Web Savings", "category": "high_yield_savings",
        "published_yield": "3.10", "yield_convention": "bank_apy", "observation_date": LAST_DAY.isoformat(),
        "source_reference": "test fixture"}, follow_redirects=False)
    assert r.status_code == 303 and "added=" in r.headers["location"]
    bad = client.post("/cash", data={
        "provider": "X", "product_name": "Y", "category": "government_mmf", "published_yield": "3",
        "yield_convention": "sec_7day_yield", "observation_date": LAST_DAY.isoformat(),
        "source_reference": "t", "deposit_insurance": "fdic_insured"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    r = client.get("/cash?capital=50000")
    assert r.status_code == 200 and "Web Savings" in r.text and "benchmark · not executable" in r.text
    assert "(1 + " in r.text and "used as published" in r.text  # normalization formulas are shown
    assert "Personal cash holdings" in r.text and "none recorded" in r.text
    r = client.post("/cash/product", data={"provider_product": "Synthetic Bank||Web Savings",
                                           "role": "personal_holding", "liquidity_requirement": "same-day"},
                    follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"]
    r = client.post("/cash/balance", data={"provider_product": "Synthetic Bank||Web Savings", "balance_usd": "1,250.50",
                                           "as_of_date": LAST_DAY.isoformat()}, follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"]
    r = client.get("/cash")
    assert "$1,250.50" in r.text and "same-day" in r.text
    assert client.get("/research").status_code == 200
    write_report(build_context(seeded, settings, now=NOW), settings)
    r = client.get("/research")
    assert r.status_code == 200 and "Daily Cash &amp; Rates Report" in r.text
    assert client.get(f"/reports/{LAST_DAY.isoformat()}.json").status_code == 200
    assert client.get("/reports/../../etc/passwd").status_code == 404
    assert client.get("/static/plotly.min.js").status_code == 200


def test_valuation_page_renders(seeded):
    from fixed_income_lab.web.app import app

    client = TestClient(app)
    r = client.get("/valuation?face=1000&coupon=5&maturity=10&frequency=2&mode=yield&market_yield=6")
    assert r.status_code == 200
    t = r.text
    assert "$925.61" in t and "discount" in t  # 10y 5% semiannual at 6% -> 92.5612626 per 100
    assert "hypothetical" in t.lower() and "not forecasts" in t
    for shift in ("-200 bps", "-100 bps", "-50 bps", "+0 bps", "+50 bps", "+100 bps", "+200 bps"):
        assert shift in t
    assert "Mark-to-market" in t and "contractual" in t.lower() and "Cash flow schedule" in t
    r = client.get("/valuation?face=1000&coupon=5&maturity=10&frequency=2&mode=price&price=925.61")
    assert r.status_code == 200 and "6.000" in r.text
    r = client.get("/valuation?ref=us_treasury_10y")  # reference yield from the latest official benchmark
    assert r.status_code == 200 and "TSY_10Y" in r.text
    r = client.get("/valuation?maturity=-1")
    assert r.status_code == 200 and "Cannot value this bond" in r.text


def test_no_transaction_capability():
    src = Path(REPO / "src").rglob("*.py")
    text = " ".join(p.read_text().lower() for p in src)
    for word in ("place_order", "submit_order", "brokerage_api", "execute_trade"):
        assert word not in text
