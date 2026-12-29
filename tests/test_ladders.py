"""v0.3 capital maturity engine: deterministic examples with independently derived values (synthetic yields)."""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from fixed_income_lab.config import TaxProfile
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.research import ladders as L

D = Decimal
START = date(2027, 1, 4)  # a Monday
CASH = L.CashRate(D("4.00"), "Synthetic Bank", "published_source")
# Simple illustrative profile: Treasury interest 30% (federal only), cash interest 35% (federal + state).
PROFILE = TaxProfile("illustrative_unconfirmed", "test", D("30"), D("5"), D("0"), D("0"), False)
TOL = D("1e-20")


def yields(**over) -> dict[str, L.TermYield]:
    out = {}
    for k, t in L.TERMS.items():
        v = over.get(k, D("4.00"))
        out[k] = L.TermYield(t, v, None if v is None else f"SYN_{k}", "SYNTHETIC", START, fr.CURRENT)
    return out


def inputs(**kw) -> L.ModelInputs:
    base = dict(start=START, horizon_months=12, cash=CASH, profile=PROFILE)
    return L.ModelInputs(**(base | kw))


def spec(cash="0", alloc=(), rolling=True) -> L.StrategySpec:
    return L.StrategySpec("t", "test", "custom_ladder", D(cash), tuple((k, D(a)) for k, a in alloc), rolling)


# ----------------------------------------------------------------------------------------- bill arithmetic

def test_bill_prices_match_treasury_investment_rate_definition():
    y = Fraction(4, 100)
    p91 = 100 / (1 + y * Fraction(91, 365))
    assert abs(L.bill_price_per_100(D("4.00"), 91) - D(p91.numerator) / D(p91.denominator)) < TOL
    p364 = 100 / ((1 + y / 2) * (1 + y * (Fraction(364, 365) - Fraction(1, 2))))
    assert abs(L.bill_price_per_100(D("4.00"), 364) - D(p364.numerator) / D(p364.denominator)) < TOL
    for days in (28, 91, 182, 364):  # round trip through Treasury's investment-rate formula
        assert abs(L.bey_from_price(L.bill_price_per_100(D("4.37"), days), days) - D("4.37")) < D("1e-25")
    disc = (100 - p91) / 100 * Fraction(360, 91) * 100
    bdr = L.bank_discount_rate(L.bill_price_per_100(D("4.00"), 91), 91)
    assert abs(bdr - D(disc.numerator) / D(disc.denominator)) < TOL
    assert L.bank_discount_rate(L.bill_price_per_100(D("4.00"), 91), 91) < D("4.00")


def test_add_months_clamps_month_end():
    assert L.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert L.add_months(date(2027, 11, 30), 3) == date(2028, 2, 29)


# -------------------------------------------------------------------------------------- allocation rules

def test_allocations_conserve_capital_equal_and_custom():
    cfg = L.BuilderConfig(capital=D("10000.01"), cash_usd=D("1000"), ladder_terms=("1m", "3m", "6m"),
                          custom=(("3m", D("2500")), ("12m", D("2500"))))
    specs = {s.strategy_id: s for s in L.build_strategies(cfg)}
    assert all(s.capital == D("10000.01") for s in specs.values())
    eq = dict(specs["equal_ladder"].allocations)
    assert eq == {"1m": D("3333.33"), "3m": D("3333.33"), "6m": D("3333.35")}
    assert dict(specs["cash_and_ladder"].allocations) == {"1m": D("3000.00"), "3m": D("3000.00"),
                                                          "6m": D("3000.01")}
    custom = specs["custom_ladder"]
    assert custom.cash_usd == D("5000.01") and "unallocated" in custom.note  # remainder held in cash, not invested
    assert specs["single_3m"].allocations == (("3m", D("10000.01")),) and specs["cash_only"].cash_usd == D("10000.01")
    with pytest.raises(ValueError, match="exceed capital"):
        L.build_strategies(L.BuilderConfig(capital=D("1000"), cash_usd=D("600"), custom=(("3m", D("500")),)))
    with pytest.raises(ValueError):
        L.build_strategies(L.BuilderConfig(capital=D("1000"), cash_usd=D("1001")))
    with pytest.raises(ValueError, match="unknown term"):
        L.build_strategies(L.BuilderConfig(capital=D("1000"), ladder_terms=("5m",)))


# ------------------------------------------------------------------------------------- proceeds and dates

def test_non_rolling_bill_proceeds_and_dates():
    r = L.simulate(spec(alloc=(("3m", "10000"),), rolling=False), yields(), inputs(horizon_months=6))
    t = r.tranches[0]
    assert t.maturity_date == START + timedelta(days=91) == date(2027, 4, 5)
    face = Fraction(10000) * (1 + Fraction(4, 100) * Fraction(91, 365))
    assert abs(t.face - D(face.numerator) / D(face.denominator)) < TOL
    assert [(e.date, e.kind) for e in r.events] == [(START, "purchase"), (date(2027, 4, 5), "maturity"),
                                                   (date(2027, 4, 5), "to_cash")]
    # proceeds then earn the cash APY until the horizon (2027-07-04, 90 days later)
    expected = t.face * (D("1.04") ** (D(90) / D(365)))
    assert abs(r.horizon.cash - expected) < D("1e-18") and r.horizon.invested == 0
    assert r.reinvested_count == 0 and r.first_maturity == date(2027, 4, 5)


def test_rolling_with_partial_reinvestment_period_at_horizon():
    """3M bills rolled over 6 months (181 days): bought day 0 and day 91; the second matures on day 182, one day
    after the horizon, so it is open at the horizon and accreted for 90 of its 91 days."""
    r = L.simulate(spec(alloc=(("3m", "10000"),)), yields(), inputs(horizon_months=6))
    g = 1 + D("0.04") * D(91) / D(365)
    assert [t.purchase_date for t in r.tranches] == [START, date(2027, 4, 5)]
    assert r.tranches[1].cost == r.tranches[0].face and r.reinvested_count == 1
    expected_total = D(10000) * g * g ** (D(90) / D(91))
    assert abs(r.horizon.total - expected_total) < D("1e-18")
    assert abs(r.gross_income - (expected_total - 10000)) < D("1e-18")
    assert r.treasury_interest_accrued > 0 and r.horizon.rollable == r.tranches[0].face


def test_cash_only_compounds_to_apy_over_a_year_and_taxes():
    r = L.simulate(spec(cash="10000"), yields(), inputs())
    assert (r.inputs.horizon_end - START).days == 365
    assert abs(r.gross_income - D("400")) < D("1e-22")  # (1.04)^(365/365): monthly crediting changes nothing
    assert abs(r.after_tax_income - D("260")) < D("1e-22")  # 35% cash tax rate
    assert abs(r.after_tax_annualized - D("2.6")) < D("1e-20")
    assert r.variable_rate_income_share == 100 and r.mtm_plus_100bp == 0


def test_income_equals_value_growth_for_every_strategy_and_mode():
    cfg = L.BuilderConfig(capital=D("40000"), cash_usd=D("10000"), custom=(("3m", D("10000")), ("12m", D("10000"))))
    for mode in L.REINVESTMENT_MODES:
        for s in L.build_strategies(cfg):
            r = L.simulate(s, yields(**{"1m": D("4.31"), "12m": D("4.73")}), inputs(reinvestment=mode))
            assert abs(r.horizon.total - s.capital - r.gross_income) < D("1e-18"), (mode, s.strategy_id)


# ---------------------------------------------------------------------------------- tax conventions

def test_three_tax_conventions_closed_form():
    s = spec(alloc=(("3m", "10000"),))
    g = 1 + D("0.04") * D(91) / D(365)
    tail = g ** (D(1) / D(91))  # fifth bill bought on day 364, accreted 1 day at the horizon (day 365)
    gross = L.simulate(s, yields(), inputs(reinvestment=L.GROSS))
    assert abs(gross.horizon.total - D(10000) * g ** 4 * tail) < D("1e-18")
    after = L.simulate(s, yields(), inputs(reinvestment=L.AFTER_TAX))
    a, aside = D(10000), D(0)
    for _ in range(4):
        aside += a * (g - 1) * D("0.30")
        a = a * (1 + (g - 1) * D("0.70"))
    assert abs(after.horizon.set_aside - aside) < D("1e-18")
    assert abs(after.horizon.total - (a * tail + aside)) < D("1e-18")
    dist = L.simulate(s, yields(), inputs(reinvestment=L.DISTRIBUTED))
    assert abs(dist.horizon.distributed - 4 * D(10000) * (g - 1)) < D("1e-18")
    assert abs(dist.horizon.total - (D(10000) * tail + 4 * D(10000) * (g - 1))) < D("1e-18")
    assert gross.gross_income > after.gross_income > dist.gross_income
    for r in (gross, after, dist):  # Treasury interest only: tax = 30% of income
        assert abs(r.tax - r.gross_income * D("0.30")) < D("1e-20")


# ------------------------------------------------------------------------------------------- scenarios

def test_scenarios_change_only_new_purchases():
    s = spec(alloc=(("3m", "10000"),))
    base = L.simulate(s, yields(), inputs())
    up = L.simulate(s, yields(), inputs(shift_bps=100))
    assert up.tranches[0].face == base.tranches[0].face and up.tranches[0].yield_pct == D("4.00")  # locked
    assert all(t.yield_pct == D("5.00") and t.shift_bps == 100 for t in up.tranches[1:])
    later = L.simulate(s, yields(), inputs(shift_bps=100, effective_date=date(2027, 5, 1)))
    assert [t.yield_pct for t in later.tranches] == [D("4.00"), D("4.00"), D("5.00"), D("5.00"), D("5.00")]
    non_roll = spec(alloc=(("3m", "10000"),), rolling=False)
    a = L.simulate(non_roll, yields(), inputs(shift_bps=-200, cash_follows_shift=False))
    b = L.simulate(non_roll, yields(), inputs())
    assert a.gross_income == b.gross_income  # nothing reinvested in bills, cash held fixed
    floored = L.simulate(s, yields(), inputs(shift_bps=-500))
    assert floored.tranches[1].yield_pct == 0 and any("floored" in w for w in floored.warnings)


def test_cash_follows_scenario_from_effective_date():
    c = spec(cash="10000")
    assert abs(L.simulate(c, yields(), inputs(shift_bps=-100)).gross_income - D("300")) < D("1e-22")
    assert abs(L.simulate(c, yields(), inputs(shift_bps=-100, cash_follows_shift=False)).gross_income
               - D("400")) < D("1e-22")


def test_compare_runs_all_scenarios_and_tax_modes():
    cfg = L.BuilderConfig(capital=D("12000"), cash_usd=D("3000"), min_liquidity=D("5000"))
    comp = L.compare(cfg, yields(), CASH, PROFILE, START)
    assert [row.shift_bps for row in comp.scenarios] == list(L.DEFAULT_SHIFTS_BPS)
    assert comp.scenarios[3].results is comp.results
    assert set(comp.tax_modes) == set(L.REINVESTMENT_MODES)
    assert comp.liquidity_shortfall["cash_and_ladder"] == D("2000") and comp.liquidity_shortfall["cash_only"] == 0
    assert comp.liquidity_shortfall["equal_ladder"] == D("5000")
    assert comp.checkpoints == [date(2027, 2, 4), date(2027, 4, 4), date(2027, 7, 4), date(2028, 1, 4)]


# ------------------------------------------------------------------------------ availability and matching

def test_capital_availability_and_requirement_matching():
    s = spec(cash="4000", alloc=(("1m", "4000"), ("3m", "4000")))
    reqs = [L.Requirement("now", D("5000"), START, "user_entered"),
            L.Requirement("mid-Feb", D("8000"), date(2027, 2, 15), "user_entered"),
            L.Requirement("too big", D("20000"), date(2027, 3, 1), "user_entered"),
            L.Requirement("later", D("1000"), date(2028, 6, 1), "user_entered"),
            L.Requirement("bucket", D("8500"), date(2027, 4, 10), "bucket_hypothetical", date(2027, 2, 15), False)]
    r = L.simulate(s, yields(), inputs(), tuple(q.date for q in reqs) + (date(2027, 2, 15),))
    m = {x.requirement.name: x for x in L.match_requirements(r, reqs)}
    now = m["now"]
    assert now.accessible == D("4000") and now.shortfall == D("1000") and now.depends_on_early_liquidation
    assert any("Early liquidation is not modeled" in f for f in now.flags)
    feb = m["mid-Feb"]  # 1M matured 2027-02-01 and rolled: its proceeds count if rolling stops
    g1 = 1 + D("0.04") * D(28) / D(365)
    cash_feb = D(4000) * D("1.04") ** (D(42) / D(365))
    assert abs(feb.accessible_if_rolling_stopped - (cash_feb + D(4000) * g1)) < D("1e-18")
    assert feb.shortfall == 0 and [d for d, _, _ in feb.maturities_before] == [date(2027, 2, 1)]
    assert feb.cumulative_required == D("13000") and feb.cumulative_shortfall > 0
    assert m["too big"].insufficient_capital and not m["too big"].depends_on_early_liquidation
    assert not m["later"].evaluated and "horizon" in m["later"].flags[0]
    b = m["bucket"]  # met on its expected date, short if needed at its earliest date
    assert b.shortfall == 0 and b.earliest_date_shortfall > 0
    strict = L.Requirement("no early sale", D("5000"), START, "bucket_actual", None, False)
    flags = L.match_requirements(r, [strict])[0].flags
    assert any("not acceptable" in f for f in flags)


def test_missing_benchmark_is_never_substituted_and_stale_is_flagged():
    ys = yields(**{"2m": None})
    ys["6m"] = L.TermYield(L.TERMS["6m"], D("4.5"), "SYN_6m", "SYNTHETIC", START - timedelta(days=20), fr.STALE)
    comp = L.compare(L.BuilderConfig(capital=D("12000")), ys, CASH, PROFILE, START)
    assert not comp.results["equal_ladder"].ok and "2M" in comp.results["equal_ladder"].unavailable
    assert comp.results["cash_only"].ok and comp.results["single_3m"].ok
    assert comp.matches["equal_ladder"] == []
    six = L.simulate(spec(alloc=(("6m", "1000"),)), ys, inputs())
    assert six.ok and any("stale" in w for w in six.warnings)
    d = L.comparison_dict(comp)
    eq = next(x for x in d["strategies"] if x["strategy_id"] == "equal_ladder")
    assert eq["modeled"] is False and "income" not in eq and eq["acquisition_eligible"] is False
