"""Manual cash observations: history preservation, defaults, eligibility."""

import sqlite3
from datetime import date, timedelta

import pytest
from conftest import LAST_DAY
from pydantic import ValidationError

from fixed_income_lab.market.benchmarks import build_snapshot
from fixed_income_lab.research import cash as cash_mod

TODAY = LAST_DAY + timedelta(days=1)


def obs(**kw):
    base = dict(provider="Test Bank (synthetic)", product_name="Savings", category="high_yield_savings",
                published_yield="4.05", yield_convention="bank_apy", observation_date=LAST_DAY.isoformat(),
                source_reference="test fixture")
    return cash_mod.CashObservationIn(**(base | kw))


def test_rate_history_is_append_only(conn):
    cash_mod.add_observation(conn, obs(published_yield="4.05", observation_date="2026-11-01"))
    cash_mod.add_observation(conn, obs(published_yield="3.90"))
    assert len(cash_mod.all_observations(conn)) == 2
    latest = cash_mod.latest_by_product(conn)
    assert len(latest) == 1 and latest[0]["published_yield"] == "3.90"
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE cash_observations SET published_yield='9'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM cash_observations")


def test_category_defaults_do_not_assume_fund_exemption():
    bank = obs()
    assert (bank.state_tax_treatment, bank.local_tax_treatment, bank.tax_treatment_basis) == (
        "taxable", "taxable", "verified")
    fund = obs(category="treasury_mmf", yield_convention="sec_7day_yield")
    assert (fund.state_tax_treatment, fund.local_tax_treatment, fund.tax_treatment_basis) == (
        "unknown", "unknown", "unknown")
    assert fund.deposit_insurance == "not_insured" and fund.expense_treatment.startswith("net of fund expenses")


def test_validation_rules():
    with pytest.raises(ValidationError):
        obs(category="government_mmf", deposit_insurance="fdic_insured")  # MMF is not FDIC-insured
    with pytest.raises(ValidationError):
        obs(published_yield=4.05)  # floats refused
    with pytest.raises(ValidationError):
        obs(state_tax_treatment="partial")  # needs a fraction
    with pytest.raises(ValidationError):
        obs(observation_date=(date.today() + timedelta(days=3)).isoformat())
    with pytest.raises(ValidationError):
        obs(yield_convention="constant_maturity_par_yield")


def test_desk_ranks_only_current_comparable_products(seeded, settings):
    cash_mod.add_observation(seeded, obs(provider="Fresh Bank (synthetic)"))
    cash_mod.add_observation(seeded, obs(provider="Old Bank (synthetic)", published_yield="5.50",
                                         observation_date=(LAST_DAY - timedelta(days=60)).isoformat()))
    cash_mod.add_observation(seeded, obs(provider="Discount (synthetic)", published_yield="6.00",
                                         yield_convention="treasury_bill_discount_yield"))
    cash_mod.add_observation(seeded, obs(provider="Fund (synthetic)", category="treasury_mmf",
                                         yield_convention="sec_7day_yield", published_yield="4.10"))
    snap = build_snapshot(seeded, TODAY, 2)
    desk = cash_mod.build_cash_desk(seeded, snap, settings.tax_profile, settings.default_capital_usd,
                                    settings.cash_benchmark_series, settings.primary_benchmark_series, 14)
    by = {p.provider: p for p in desk.products}
    assert by["Fresh Bank (synthetic)"].eligible
    assert not by["Old Bank (synthetic)"].eligible  # stale: higher yield but not ranked
    assert not by["Discount (synthetic)"].eligible and by["Discount (synthetic)"].after_tax_yield is None
    fund = by["Fund (synthetic)"]
    assert fund.eligible and any("unknown" in c for c in fund.caveats)
    assert [p.eligible for p in desk.products] == sorted([p.eligible for p in desk.products], reverse=True)
    assert desk.primary_benchmark and desk.primary_benchmark.kind == "market_benchmark"
    assert all(b.tax_treatment.state == "exempt" for b in desk.benchmarks)
    assert "NOT FDIC-insured" in fund.risk
