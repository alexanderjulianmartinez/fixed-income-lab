"""Bond valuation: deterministic reference cases with independently derived values."""

from decimal import Decimal

import pytest

from fixed_income_lab.valuation.bonds import (
    DEFAULT_SHIFTS_BPS,
    Bond,
    accrued_interest,
    cash_flows,
    clean_price,
    dirty_price,
    scenarios,
    value,
    yield_from_clean_price,
)

D = Decimal


def annuity(rate: Decimal, n: int) -> Decimal:
    """PV of 1 per period for n periods, by plain summation."""
    return sum((1 / (1 + rate) ** k for k in range(1, n + 1)), D(0))


def test_par_bond_on_coupon_date_prices_at_face():
    for freq in (1, 2, 4, 12):
        bond = Bond(D(1000), D("4.25"), D(7), freq)
        v = value(bond, ytm=D("4.25"))
        assert abs(v.clean_price - D(1000)) < D("1e-20") * D(1000)
        assert v.accrued_interest == 0
        assert v.premium_discount == "par"
        assert abs(v.current_yield - D("4.25")) < D("1e-20")


def test_discount_and_premium_reference_prices():
    bond = Bond(D(100), D(5), D(10), 2)
    # 2.5 per half-year for 20 half-years plus 100 at the end, discounted at 3% or 2% per half-year.
    expected_discount = D("2.5") * annuity(D("0.03"), 20) + D(100) / D("1.03") ** 20
    expected_premium = D("2.5") * annuity(D("0.02"), 20) + D(100) / D("1.02") ** 20
    discount = value(bond, ytm=D(6))
    premium = value(bond, ytm=D(4))
    assert abs(discount.clean_price - expected_discount) < D("1e-25")
    assert abs(premium.clean_price - expected_premium) < D("1e-25")
    assert abs(discount.clean_price - D("92.5612626")) < D("1e-7")
    assert abs(premium.clean_price - D("108.1757167")) < D("1e-7")
    assert discount.premium_discount == "discount"
    assert premium.premium_discount == "premium"
    assert discount.clean_price_per_100 == discount.clean_price  # face is 100


@pytest.mark.parametrize(
    "bond, ytm",
    [
        (Bond(D(100), D(5), D(10), 2), D("6.3")),
        (Bond(D(1000), D("3.5"), D("7.3"), 4), D("4.1")),
        (Bond(D(100), D(0), D("4.6"), 2), D("3.9")),
        (Bond(D(100), D(0), D(30), 1), D("-0.5")),
        (Bond(D(5000), D(8), D("0.2"), 12), D("12.75")),
        (Bond(D(100), D("2.375"), D(100), 12), D("5.5")),
        (Bond(D(100), D(9), D("1.75"), 2), D("45")),
    ],
)
def test_price_yield_round_trip(bond, ytm):
    price = clean_price(bond, ytm)
    assert abs(yield_from_clean_price(bond, price) - ytm) < D("1e-9")
    assert abs(value(bond, clean_price=price).ytm - ytm) < D("1e-9")


def test_yield_solver_rejects_unreachable_price():
    bond = Bond(D(100), D(5), D(10), 2)
    with pytest.raises(ValueError):
        yield_from_clean_price(bond, D(-10))
    with pytest.raises(ValueError):
        yield_from_clean_price(bond, D("0.001"))  # would need a yield far above 100%


def test_zero_coupon_duration_and_convexity():
    bond = Bond(D(100), D(0), D(5), 2)
    v = value(bond, ytm=D(4))
    assert abs(v.macaulay_duration - D(5)) < D("1e-20")
    assert abs(v.dirty_price - D(100) / D("1.02") ** 10) < D("1e-25")
    # One cash flow at p = 10 periods: p (p + 1) / (f^2 (1 + y/f)^2).
    assert abs(v.convexity - D(110) / (D(4) * D("1.02") ** 2)) < D("1e-25")
    assert v.total_coupons == 0
    assert v.current_yield == 0


def test_known_macaulay_duration():
    bond = Bond(D(100), D(6), D(2), 1)
    v = value(bond, ytm=D(6))
    expected = (D(6) / D("1.06") + 2 * D(106) / D("1.06") ** 2) / D(100)
    assert abs(v.macaulay_duration - expected) < D("1e-25")
    assert abs(v.macaulay_duration - D("1.943396226415094339622641509")) < D("1e-25")
    assert abs(v.modified_duration - expected / D("1.06")) < D("1e-25")


def test_modified_duration_and_dv01():
    bond = Bond(D(1_000_000), D("4.5"), D(10), 2)
    v = value(bond, ytm=D(5))
    assert abs(v.modified_duration - v.macaulay_duration / D("1.025")) < D("1e-25")
    assert v.dv01 > 0
    assert abs(v.dv01 - v.dv01_duration) / v.dv01_duration < D("0.005")
    assert abs(v.dv01_duration - v.modified_duration * v.dirty_price * D("0.0001")) < D("1e-20")
    # Independent central difference.
    expected = (dirty_price(bond, D("4.99")) - dirty_price(bond, D("5.01"))) / 2
    assert abs(v.dv01 - expected) < D("1e-20")


def test_fractional_maturity_schedule_and_accrued():
    bond = Bond(D(100), D(6), D("1.75"), 2)  # x = 3.5, n = 4, w = 0.5
    flows = cash_flows(bond, D(7))
    assert [cf.number for cf in flows] == [1, 2, 3, 4]
    assert [cf.period for cf in flows] == [D("0.5"), D("1.5"), D("2.5"), D("3.5")]
    assert [cf.time_years for cf in flows] == [D("0.25"), D("0.75"), D("1.25"), D("1.75")]
    assert [cf.total for cf in flows] == [D(3), D(3), D(3), D(103)]
    assert accrued_interest(bond) == D("1.5")
    # Independent: 1.035 ** -(k - 0.5) = 1 / (1.035 ** (k - 1) * sqrt(1.035)).
    root = D("1.035").sqrt()
    expected_dirty = sum(cf.total / (D("1.035") ** (cf.number - 1) * root) for cf in flows)
    v = value(bond, ytm=D(7))
    assert abs(v.dirty_price - expected_dirty) < D("1e-25")
    assert v.clean_price == v.dirty_price - D("1.5")
    assert v.total_coupons == D(12)
    assert v.total_principal == D(100)
    assert abs(v.ytm - yield_from_clean_price(bond, v.clean_price)) < D("1e-9")


def test_scenarios_full_repricing():
    bond = Bond(D(100), D(4), D(30), 2)
    v = value(bond, ytm=D(5))
    rows = scenarios(v)
    assert [r.shift_bps for r in rows] == list(DEFAULT_SHIFTS_BPS)
    base = next(r for r in rows if r.shift_bps == 0)
    assert base.price_change == 0
    assert base.pct_change == 0
    assert base.clean_price == v.clean_price
    changes = [r.price_change for r in rows]
    assert all(a > b for a, b in zip(changes, changes[1:], strict=False))
    for r in rows:
        assert r.ytm == v.ytm + D(r.shift_bps) / D(100)
        assert abs(r.clean_price - clean_price(bond, r.ytm)) < D("1e-25")
        assert abs(r.pct_change - r.price_change / v.clean_price * 100) < D("1e-25")
        if r.shift_bps != 0:
            assert r.price_change != r.duration_estimate
    for shift in (-200, 200):
        r = next(r for r in rows if r.shift_bps == shift)
        assert abs(r.duration_convexity_estimate - r.price_change) < abs(r.duration_estimate - r.price_change)
    # Contractual totals belong to the bond and do not move with yield.
    for y in (D(3), D(5), D(7)):
        shifted = value(bond, ytm=y)
        assert shifted.total_coupons == v.total_coupons == D(120)
        assert shifted.total_principal == v.total_principal == D(100)


def test_scenario_with_impossible_yield_is_flagged():
    v = value(Bond(D(100), D(1), D(5), 1), ytm=D(1))
    (row,) = scenarios(v, (-20000,))
    assert row.clean_price is None and row.price_change is None and row.duration_estimate is None
    assert row.note.startswith("invalid")


def test_input_validation():
    with pytest.raises(TypeError):
        Bond(100.0, D(5), D(10), 2)
    with pytest.raises(TypeError):
        Bond(D(100), 5.0, D(10), 2)
    with pytest.raises(ValueError):
        Bond(D(100), D(5), D(10), 3)
    with pytest.raises(ValueError):
        Bond(D(100), D(5), D(-1), 2)
    with pytest.raises(ValueError):
        Bond(D(100), D(5), D(101), 2)
    with pytest.raises(ValueError):
        Bond(D(0), D(5), D(10), 2)
    with pytest.raises(ValueError):
        Bond(D(100), D(-1), D(10), 2)
    with pytest.raises(ValueError):
        Bond(D(100), D(5), D(10), True)
    bond = Bond("100", "5%", "10", 2)  # strings go through D()
    assert bond.coupon_rate == D(5)
    with pytest.raises(ValueError):
        value(bond)
    with pytest.raises(ValueError):
        value(bond, ytm=D(5), clean_price=D(100))
    with pytest.raises(ValueError):
        dirty_price(bond, D(-200))  # 1 + y/(100 f) = 0
    with pytest.raises(TypeError):
        dirty_price(bond, 5.0)
