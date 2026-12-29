"""Curve spreads, date alignment, changes, curves and freshness."""

from datetime import date, timedelta
from decimal import Decimal

from conftest import LAST_DAY

from fixed_income_lab.market import curves
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import aligned_difference, build_snapshot, compute_changes
from fixed_income_lab.market.series import NOMINAL, REAL, get
from fixed_income_lab.storage import db

D = Decimal


def test_spread_in_basis_points_and_aligned_dates_only():
    ten = [(date(2026, 1, 2), D("4.84")), (date(2026, 1, 5), D("4.80")), (date(2026, 1, 6), D("4.70"))]
    two = [(date(2026, 1, 2), D("4.67")), (date(2026, 1, 6), D("4.60"))]  # 2026-01-05 missing
    spread = aligned_difference(ten, two, D(100))
    assert spread == [(date(2026, 1, 2), D("17.00")), (date(2026, 1, 6), D("10.00"))]


def test_changes_in_bps_with_reference_dates():
    start = date(2026, 1, 1)
    pts = [(start + timedelta(days=i), D("4.00") + D(i) / D(100)) for i in range(0, 40)]
    ch = compute_changes(pts)
    assert ch["1_observation"].value_bps == D("1.00")
    assert ch["5_observations"].value_bps == D("5.00")
    m = ch["approx_1_month"]
    assert m.reference_date == pts[-1][0] - timedelta(days=30) and m.value_bps == D("30.00")


def test_month_change_is_none_when_history_gap_too_wide():
    pts = [(date(2026, 1, 1), D("4")), (date(2026, 3, 1), D("5"))]
    assert compute_changes(pts)["approx_1_month"].value_bps is None


def test_snapshot_derived_values_use_same_date(seeded):
    # remove the 2Y on the latest day in both sources: the 10y-2y spread falls back to the prior aligned date
    seeded.execute("UPDATE observations SET value=NULL, quality_status='missing' "
                   "WHERE series_id IN ('DGS2', 'TSY_2Y') AND observation_date=?", (LAST_DAY.isoformat(),))
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=1), 2)
    s = snap.derived["us_treasury_10y_2y_spread"]
    assert s.observation_date < LAST_DAY and s.source == "US_TREASURY"
    assert s.value == (s.inputs["us_treasury_10y"] - s.inputs["us_treasury_2y"]) * 100
    assert s.input_series == {"us_treasury_10y": "TSY_10Y", "us_treasury_2y": "TSY_2Y"}
    be = snap.derived["us_breakeven_proxy_10y"]
    assert be.spec.unit == "percent"
    assert be.value == snap.value("us_treasury_10y") - snap.value("us_treasury_real_10y")
    # both legs always come from one source; never a Treasury leg minus a FRED leg
    fred = snap.derived_by_source[("us_breakeven_proxy_10y", "FRED")]
    assert fred.input_series == {"us_treasury_10y": "DGS10", "us_treasury_real_10y": "DFII10"}


def test_curve_never_interpolates_missing_points(seeded):
    seeded.execute("DELETE FROM observations WHERE series_id='TSY_7Y' AND observation_date=?",
                   (LAST_DAY.isoformat(),))
    c = curves.curve_on(seeded, NOMINAL)
    assert c.curve_date == LAST_DAY and c.source == "US_TREASURY"
    pts = {p.spec.series_id: p.value for p in c.points}
    # the missing Treasury 7Y is not filled from FRED's DGS7, nor interpolated
    assert pts["TSY_7Y"] is None and pts["TSY_10Y"] is not None and "DGS7" not in pts
    fred = curves.curve_on(seeded, NOMINAL, source="FRED")
    fpts = {p.spec.series_id: p.value for p in fred.points}
    assert fpts["DGS2MO"] is None and fpts["DGS7"] is not None
    prior = curves.curve_on(seeded, REAL, curves.one_month_before(LAST_DAY))
    assert prior.curve_date <= LAST_DAY - timedelta(days=30)
    assert all(p.value is not None for p in prior.points)


def test_freshness_business_day_rules():
    fri, mon, tue = date(2026, 12, 11), date(2026, 12, 14), date(2026, 12, 15)
    assert fr.market_freshness(fri, mon, 2).status == fr.CURRENT  # weekend is not a failure
    assert fr.market_freshness(fri, tue, 2).business_days_elapsed == 1
    # Thanksgiving 2026-11-26 is not a business day
    assert fr.business_days_between(date(2026, 11, 25), date(2026, 11, 30)) == 1
    assert fr.market_freshness(date(2026, 12, 1), tue, 2).status == fr.STALE
    assert fr.market_freshness(None, tue, 2).status == fr.MISSING
    assert fr.market_freshness(None, tue, 2, available=False).status == fr.UNAVAILABLE
    assert fr.cash_freshness(date(2026, 11, 1), tue, 14).status == fr.STALE
    assert fr.cash_freshness(date(2026, 12, 10), tue, 14).status == fr.CURRENT


def test_snapshot_marks_unavailable_and_stale(seeded):
    snap = build_snapshot(seeded, LAST_DAY + timedelta(days=10), 2)
    assert snap.series["DGS2MO"].freshness.status == fr.UNAVAILABLE
    assert snap.benchmarks["us_treasury_10y"].freshness.status == fr.STALE
    assert db.coverage(seeded)


def test_series_registry_units():
    s = get("DFII10")
    assert s.unit == "percent" and s.yield_convention == "constant_maturity_real_par_yield"
    assert get("DGS3MO").benchmark_id == "us_treasury_3m" and get("DGS3MO").maturity_years == 0.25
