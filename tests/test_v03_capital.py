"""v0.3 integration: capital buckets, report section, capital alternatives export, Capital Maturity page."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import jsonschema
import pytest
from conftest import LAST_DAY, NOW, REPO
from fastapi.testclient import TestClient
from pydantic import ValidationError

from fixed_income_lab.exports import capital_alternatives as ca
from fixed_income_lab.exports import market_benchmarks as mb
from fixed_income_lab.market.benchmarks import build_snapshot
from fixed_income_lab.reports.daily import build_context, render_markdown, report_dict
from fixed_income_lab.research import buckets as bk
from fixed_income_lab.research import cash as cash_mod
from fixed_income_lab.research import ladders as L
from fixed_income_lab.research.study import MissingReference, build_study_guide

D = Decimal


def _cash(conn, **kw):
    base = dict(provider="Synthetic Cash Co", product_name="Cash Account", category="cash_sweep",
                published_yield="4.05", yield_convention="bank_apy", observation_date=LAST_DAY.isoformat(),
                source_reference="test fixture", verification_status="user_reported_unconfirmed")
    cash_mod.add_observation(conn, cash_mod.CashObservationIn(**(base | kw)))
    cash_mod.set_product(conn, base["provider"], base["product_name"], role="personal_holding")


def test_buckets_crud_validation_and_requirements(conn):
    assert bk.list_buckets(conn) == []  # nothing is reserved or created automatically
    bid = bk.save_bucket(conn, bk.BucketIn(name="Travel", amount_usd="5,000", required_date="2027-05-01",
                                           earliest_withdrawal_date="2027-04-01", min_immediate_liquidity_usd="0"))
    bk.save_bucket(conn, bk.BucketIn(name="Emergency reserves", amount_usd="30000", amount_basis="hypothetical",
                                     min_immediate_liquidity_usd="10000"))
    bk.save_bucket(conn, bk.BucketIn(name="Travel", amount_usd="6000", required_date="2027-05-01"))  # update
    rows = {b.name: b for b in bk.list_buckets(conn)}
    assert rows["Travel"].id == bid and rows["Travel"].amount_usd == D("6000")
    assert rows["Emergency reserves"].amount_basis == "hypothetical"
    assert bk.total_min_liquidity(list(rows.values())) == D("10000")
    reqs = bk.requirements_from(list(rows.values()))
    assert [(r.name, r.amount, r.basis) for r in reqs] == [("Travel", D("6000"), "bucket_hypothetical")]  # undated
    with pytest.raises(ValidationError):
        bk.BucketIn(name="x", amount_usd="1", earliest_withdrawal_date="2027-06-01", required_date="2027-05-01")
    with pytest.raises(ValidationError):
        bk.BucketIn(name="x", amount_usd="-1")
    assert bk.delete_bucket(conn, bid) and not bk.delete_bucket(conn, bid)
    assert all(name and purpose for name, purpose in bk.TEMPLATES.values())


def test_default_cash_rate_prefers_personal_holding_and_keeps_status(conn):
    assert L.default_cash_rate(conn) is None
    assert L.default_cash_rate(conn, D("3.5")).verification == "assumption"
    cash_mod.add_observation(conn, cash_mod.CashObservationIn(
        provider="Other Bank", product_name="Savings", category="high_yield_savings", published_yield="3.35",
        yield_convention="bank_apy", observation_date=LAST_DAY.isoformat(), source_reference="t"))
    _cash(conn, observation_date=(LAST_DAY - timedelta(days=3)).isoformat())
    rate = L.default_cash_rate(conn)
    assert rate.apy == D("4.05") and rate.verification == "user_reported_unconfirmed"


def test_report_and_capital_export_from_settings(seeded, settings):
    ctx = build_context(seeded, settings, now=NOW)
    assert ctx.capital is None and "no APY-quoted cash product" in ctx.capital_note
    _cash(seeded)
    bk.save_bucket(seeded, bk.BucketIn(name="Planned purchase", amount_usd="4000",
                                       required_date=(LAST_DAY + timedelta(days=60)).isoformat()))
    ctx = build_context(seeded, settings, now=NOW)
    comp = ctx.capital
    assert comp is not None and comp.inputs.cash.verification == "user_reported_unconfirmed"
    assert {s.strategy_id for s in comp.specs} == {"cash_only", "single_3m", "equal_ladder", "custom_ladder",
                                                   "cash_and_ladder"}
    assert all(r.ok for r in comp.results.values())  # synthetic seed publishes all six bill benchmarks
    rep = report_dict(ctx)
    assert rep["capital_maturity"]["hypothetical"] is True
    md = render_markdown(rep)
    assert "## Capital maturity analysis (hypothetical)" in md and "Planned purchase" in md and "not forecasts" in md

    path = ca.write_export(comp, ctx.generated_at, ctx.nominal.curve_date, settings.exports_dir)
    assert path.name == "capital_alternatives.v1.json"
    data = json.loads(path.read_text())
    jsonschema.validate(data, ca.json_schema())
    assert data["schema_version"] == "1.0" and data["hypothetical"] is True and data["capital_basis"] == "hypothetical"
    assert all(s["hypothetical"] and not s["executable"] and not s["acquisition_eligible"] for s in data["strategies"])
    assert all(isinstance(s["income"]["after_tax_usd"], str) for s in data["strategies"])  # exact decimal strings
    assert {b["series_id"] for b in data["benchmark_inputs"]} >= {"TSY_1M", "TSY_2M", "TSY_4M", "TSY_1Y"}
    assert any("user_reported_unconfirmed" in w for w in data["warnings"])
    assert data["requirements"][0]["matches"][0]["name"] == "Planned purchase"
    assert [s["shift_bps"] for s in data["scenarios"]] == list(L.DEFAULT_SHIFTS_BPS)
    # the market benchmark contract is unchanged and still validates alongside
    jsonschema.validate(json.loads(mb.write_export(ctx, settings.exports_dir).read_text()), mb.json_schema())


def test_committed_capital_schema_matches_model():
    committed = json.loads((REPO / "schemas" / ca.SCHEMA_FILENAME).read_text())
    assert committed == ca.json_schema(), "regenerate schemas/ with `uv run python scripts/write_schema.py`"


def test_ladders_page_renders_and_manages_buckets(seeded):
    from fixed_income_lab.web.app import app

    _cash(seeded)
    client = TestClient(app)
    r = client.get("/ladders")
    assert r.status_code == 200
    for text in ("Strategy comparison", "Reinvestment scenarios", "Tax and compounding conventions",
                 "Capital buckets", "Hypothetical model", "not forecasts", "user_reported_unconfirmed",
                 "Cash savings only", "Equal-weight ladder", "13-week bill"):
        assert text in r.text, text
    r = client.get("/ladders?examples=1")
    assert "Longer-term goal" in r.text and "exceeds capital" in r.text and "research example" in r.text
    r = client.get("/ladders?capital=20000&cash=2000&rolling=no&mode=after_tax_reinvested&view=equal_ladder"
                   "&reqs=Trip+%7C+5000+%7C+%2B4&y_3m=5.00&fed=24&effective=2027-03-01")
    assert r.status_code == 200 and "Trip" in r.text and "What-if override" in r.text and "user_override" in r.text
    r = client.get("/ladders?capital=100&cash=500")
    assert "Cannot model" in r.text
    r = client.post("/ladders/buckets", data={"template": "travel", "amount_usd": "5000",
                                              "required_date": "2027-05-01"}, follow_redirects=False)
    assert r.status_code == 303 and "saved=Travel" in r.headers["location"]
    assert "Travel" in client.get("/ladders").text
    bad = client.post("/ladders/buckets", data={"name": "X", "amount_usd": "-5"}, follow_redirects=False)
    assert "bucket_error=" in bad.headers["location"]
    bid = bk.list_buckets(seeded)[0].id
    assert client.post(f"/ladders/buckets/{bid}/delete", follow_redirects=False).status_code == 303
    assert bk.list_buckets(seeded) == []


def test_study_guide_ladder_sections(seeded):
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)
    cash = L.CashRate(D("4.05"), "Synthetic Cash Co", "user_reported_unconfirmed")
    from fixed_income_lab.config import load_settings

    text = build_study_guide(snap, datetime(2026, 12, 16, tzinfo=UTC), cash, load_settings().tax_profile,
                             LAST_DAY + timedelta(days=1))
    for n in range(9, 17):
        assert f"\n## {n}. " in text
    assert "discount securities" in text and "TSY_2M" in text and "user_reported_unconfirmed" in text
    seeded.execute("DELETE FROM observations WHERE series_id='TSY_4M'")
    with pytest.raises(MissingReference):
        build_study_guide(build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2),
                          datetime(2026, 12, 16, tzinfo=UTC), cash, load_settings().tax_profile)
