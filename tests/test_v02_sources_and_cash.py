"""v0.2: official Treasury source, source-specific persistence and selection, discrepancies, transparent
normalization, cash roles and balances. Treasury fixtures are real excerpts (see tests/fixtures/README.md)."""

import sqlite3
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from conftest import FIXTURES, LAST_DAY

from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import build_snapshot, compare_sources
from fixed_income_lab.market.ingest import ingest
from fixed_income_lab.market.series import get, series_for
from fixed_income_lab.research import cash as cash_mod
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import taxes as tx
from fixed_income_lab.sources.base import SeriesUnavailable, SourceError
from fixed_income_lab.sources.treasury import NOMINAL_DATASET, REAL_DATASET, TreasuryClient, parse_dataset
from fixed_income_lab.storage import db

D = Decimal
NOMINAL_CSV = (FIXTURES / "treasury_nominal_excerpt.csv").read_text()
REAL_CSV = (FIXTURES / "treasury_real_excerpt.csv").read_text()
FRED_CSV = "observation_date,DGS3MO\n2026-12-14,4.39\n2026-12-15,4.39\n"


# ------------------------------------------------------------------------------------------ Treasury parsing

def test_parse_real_treasury_nominal_excerpt():
    by = parse_dataset(NOMINAL_CSV, NOMINAL_DATASET)
    assert set(by) == {1, 2, 3, 4, 6, 12, 24, 36, 60, 84, 120, 240, 360}  # "1.5 Month" is ignored
    m3 = {o.observation_date: o.value for o in by[3]}
    assert m3[date(2026, 12, 16)] == D("4.39") and isinstance(m3[date(2026, 12, 16)], Decimal)
    two = {o.observation_date: o.value for o in by[2]}
    four = {o.observation_date: o.value for o in by[4]}
    assert two[date(2026, 12, 16)] == D("4.40") and four[date(2026, 12, 16)] == D("4.50")
    # blank cells are missing, never zero: 2 Mo started 2018-10-16; 4 Mo did not exist in 2018
    assert two[date(2018, 10, 15)] is None and two[date(2018, 10, 16)] == D("2.22")
    assert four[date(2018, 10, 17)] is None


def test_parse_real_treasury_real_excerpt_blank_long_end():
    by = parse_dataset(REAL_CSV, REAL_DATASET)
    assert set(by) == {60, 84, 120, 240, 360}
    r30 = {o.observation_date: o.value for o in by[360]}
    assert r30[date(2026, 12, 16)] == D("3.19") and r30[date(2004, 7, 26)] is None


def test_parse_rejects_html_and_unknown_columns():
    with pytest.raises(SourceError):
        parse_dataset("<!DOCTYPE html><html>", NOMINAL_DATASET)
    with pytest.raises(SourceError):
        parse_dataset('Date,"9 Mo"\n12/16/2026,4.1\n', NOMINAL_DATASET)


def _tsy(handler=None) -> TreasuryClient:
    def default(request):
        return httpx.Response(200, text=REAL_CSV if "real" in request.url.params["type"] else NOMINAL_CSV)

    return TreasuryClient(client=httpx.Client(transport=httpx.MockTransport(handler or default)),
                          today=date(2026, 12, 17))


def test_treasury_ingest_covers_2m_4m_and_trims_only_leading_blanks(conn):
    s = ingest(conn, _tsy(), "backfill", specs=(get("TSY_2M"), get("TSY_4M"), get("TSY_3M")))
    assert not s.failures and s.source == "US_TREASURY"
    cov = {c["series_id"]: c for c in db.coverage(conn)}
    # 2M: 2018-10-15 (before the first publication) is not stored; 2018-10-16 onward is
    assert (cov["TSY_2M"]["first_observed"], cov["TSY_2M"]["last_observed"]) == ("2018-10-16", "2026-12-16")
    assert cov["TSY_2M"]["missing_count"] == 0
    assert (cov["TSY_4M"]["first_observed"], cov["TSY_4M"]["observed_count"]) == ("2026-12-14", 3)
    row = conn.execute("SELECT source, source_reference FROM observations WHERE series_id='TSY_2M' "
                       "ORDER BY observation_date DESC").fetchone()
    assert row["source"] == "US_TREASURY" and "home.treasury.gov" in row["source_reference"]


def test_treasury_missing_column_is_unavailable():
    client = _tsy(lambda r: httpx.Response(200, text='Date,"3 Mo"\n12/16/2026,4.39\n'))
    with pytest.raises(SeriesUnavailable):
        client.fetch("TSY_2M")


def test_sources_persist_separately_and_never_overwrite(conn):
    ingest(conn, _tsy(), "backfill", specs=(get("TSY_3M"),))
    from fixed_income_lab.sources.fred import FredClient

    fc = FredClient(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=FRED_CSV))))
    ingest(conn, fc, "backfill", specs=(get("DGS3MO"),))
    rows = conn.execute("SELECT source, series_id, value FROM observations WHERE observation_date='2026-12-15' "
                        "AND category='nominal_treasury_cmt' AND maturity_months=3 ORDER BY source").fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [("FRED", "DGS3MO", "4.39"), ("US_TREASURY", "TSY_3M", "4.39")]
    # re-ingesting Treasury leaves the FRED row untouched
    ingest(conn, _tsy(), "backfill", specs=(get("TSY_3M"),))
    assert conn.execute("SELECT COUNT(*) FROM observations WHERE series_id='DGS3MO'").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM observation_revisions").fetchone()[0] == 0


# ------------------------------------------------------------------------------------------ source selection

def test_selection_prefers_treasury_on_ties_and_fred_only_when_newer(seeded):
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)
    b = snap.benchmarks["us_treasury_10y"]
    assert b.source == "US_TREASURY" and b.spec.series_id == "TSY_10Y"  # same date: Treasury wins
    assert [a.spec.series_id for a in snap.alternates["us_treasury_10y"]] == ["DGS10"]
    seeded.execute("DELETE FROM observations WHERE series_id='TSY_10Y' AND observation_date=?",
                   (LAST_DAY.isoformat(),))
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)
    assert snap.benchmarks["us_treasury_10y"].source == "FRED"  # FRED strictly newer
    assert snap.series["TSY_10Y"].observation_date < LAST_DAY  # both remain visible
    # 2M/4M exist only from Treasury
    assert snap.benchmarks["us_treasury_2m"].spec.series_id == "TSY_2M"
    assert snap.series["DGS4MO"].freshness.status == fr.UNAVAILABLE
    assert series_for("us_treasury_4m", "FRED").series_id == "DGS4MO"


def test_discrepancies_are_exposed_not_reconciled(seeded):
    seeded.execute("UPDATE observations SET value='4.43' WHERE series_id='TSY_10Y' AND observation_date=?",
                   (LAST_DAY.isoformat(),))
    nxt = LAST_DAY + timedelta(days=1)
    spec = get("TSY_3M")
    db.upsert_observations(seeded, spec, [(nxt, D("4.20"))], "synthetic://tests", db.utcnow())
    cmp = compare_sources(seeded, nxt + timedelta(days=1))
    assert cmp.differing_observations == 1
    d = cmp.recent_differences[0]
    fred10 = seeded.execute("SELECT value FROM observations WHERE series_id='DGS10' AND observation_date=?",
                            (LAST_DAY.isoformat(),)).fetchone()[0]
    assert d.benchmark_id == "us_treasury_10y" and d.diff_bps == (D("4.43") - D(fred10)) * 100
    assert ("us_treasury_3m", nxt) in cmp.treasury_only_recent  # FRED has not published that day yet
    # both values survive
    assert seeded.execute("SELECT COUNT(*) FROM observations WHERE observation_date=? "
                          "AND category='nominal_treasury_cmt' AND maturity_months=120",
                          (LAST_DAY.isoformat(),)).fetchone()[0] == 2


# ------------------------------------------------------------------------------- normalization regression

def test_v01_2731_vs_268668_is_compounding_not_an_error(settings):
    """v0.1 reported ~2.731% for the 3M benchmark; 4.39% x 0.612 = 2.68668%. The gap is the documented
    bond-equivalent -> effective annual conversion: (1 + 4.39%/4)^4 - 1 = 4.462829...%."""
    n = cv.normalize(D("4.39"), cv.CMT_PAR, 3)
    eay = (1 + D("0.0439") / 4) ** 4 - 1
    assert n.value == (eay * 100).quantize(n.value)
    assert n.formula == "(1 + 4.39%/4)^4 − 1 = 4.4628%" and n.comparability == cv.ESTIMATE
    f = tx.fractions_for(tx.DIRECT_TREASURY, settings.tax_profile)
    rate = tx.effective_tax_rate(settings.tax_profile, f)
    assert rate == D("38.800")  # 35% federal + 3.8% NIIT; state and local exempt
    after = tx.after_tax_yield(n.value, rate)
    assert after.quantize(D("0.0001")) == D("2.7312")
    assert (D("4.39") * (1 - rate / 100)).quantize(D("0.00001")) == D("2.68668")  # quoted basis, not like-for-like
    assert tx.rate_formula(settings.tax_profile, f).endswith("= 38.800%")


def test_desk_shows_both_bases_for_benchmarks(seeded, settings):
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)
    desk = cash_mod.build_cash_desk(seeded, snap, settings.tax_profile, D("10000"), ("us_treasury_3m",),
                                    "us_treasury_3m", 14)
    b = desk.benchmarks[0]
    assert b.comparable.formula.startswith(f"(1 + {b.published_yield}%/4)^4")
    assert b.quoted_basis_after_tax == b.published_yield * (1 - b.effective_tax_rate / 100)
    assert b.after_tax_formula.endswith(f"= {b.after_tax_yield.quantize(D('0.0001'))}%")


# ------------------------------------------------------------------------------------- cash roles, balances

def _obs(**kw):
    base = dict(provider="Synthetic Cash Co", product_name="Cash Account", category="cash_sweep",
                published_yield="4.05", yield_convention="bank_apy", observation_date=LAST_DAY.isoformat(),
                source_reference="test fixture")
    return cash_mod.CashObservationIn(**(base | kw))


def test_roles_verification_and_balances(seeded, settings):
    cash_mod.add_observation(seeded, _obs(verification_status="user_reported_unconfirmed"))
    cash_mod.set_product(seeded, "Synthetic Cash Co", "Cash Account", role="personal_holding",
                         liquidity_requirement="same-day transfers")
    cash_mod.add_observation(seeded, _obs(provider="Other Bank", product_name="Savings",
                                          category="high_yield_savings", published_yield="3.35"))
    cash_mod.add_observation(seeded, _obs(provider="Acceptance", product_name="Test", published_yield="9.99",
                                          verification_status="acceptance_test"))
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)

    def desk():
        return cash_mod.build_cash_desk(seeded, snap, settings.tax_profile, D("10000"), ("us_treasury_3m",),
                                        "us_treasury_3m", 14)

    d = desk()
    rows = {r.provider: r for r in d.rows}
    mine = rows["Synthetic Cash Co"]
    assert [r.provider for r in d.personal] == ["Synthetic Cash Co"] and mine.is_personal
    assert mine.role == "personal_holding" and mine.liquidity_requirement == "same-day transfers"
    assert not mine.eligible and "unconfirmed" in mine.ineligible_reasons[0]  # never ranked as a verified rate
    assert rows["Other Bank"].role == "external_comparison" and rows["Other Bank"].eligible
    assert not rows["Acceptance"].eligible
    # no balance recorded: the planned fund is not assumed funded; hypothetical capital is separate
    assert mine.balance_usd is None and mine.income_on_balance is None and d.recorded_personal_balance is None
    assert mine.annual_income == tx.annual_income(D("10000"), mine.after_tax_yield)

    cash_mod.add_balance(seeded, cash_mod.BalanceIn(provider="Synthetic Cash Co", product_name="Cash Account",
                                                    balance_usd="5000", as_of_date=LAST_DAY.isoformat(),
                                                    source_reference="test"))
    d = desk()
    mine = next(r for r in d.rows if r.provider == "Synthetic Cash Co")
    assert mine.balance_usd == D("5000") and d.recorded_personal_balance == D("5000")
    assert mine.income_on_balance == tx.annual_income(D("5000"), mine.after_tax_yield)
    assert d.capital_usd == D("10000")  # unchanged by the recorded balance
    with pytest.raises(sqlite3.DatabaseError):
        seeded.execute("UPDATE cash_balances SET balance_usd='1'")
    with pytest.raises(sqlite3.DatabaseError):
        seeded.execute("DELETE FROM cash_balances")
    with pytest.raises(ValueError):
        cash_mod.set_product(seeded, "Synthetic Cash Co", "Cash Account", role="owner")


def test_study_guide_is_computed_from_engine_and_benchmarks(seeded):
    from datetime import UTC, datetime

    from fixed_income_lab.research.study import MissingReference, build_study_guide

    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)
    text = build_study_guide(snap, datetime(2026, 12, 16, tzinfo=UTC))
    for n in range(1, 9):
        assert f"\n## {n}. " in text
    assert "hypothetical" in text.lower() and "TSY_10Y" in text and "not forecasts" in text
    ten = snap.value("us_treasury_10y")
    assert "prices at par, $1,000.00" in text and f"{ten}% coupon" in text
    seeded.execute("DELETE FROM observations WHERE series_id IN ('TSY_REAL_10Y', 'DFII10')")
    with pytest.raises(MissingReference):  # never built from substitutes
        build_study_guide(build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2), datetime.now(UTC))
