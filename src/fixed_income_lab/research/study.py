"""Reproducible study guide: bond concepts tied to valuation-engine calculations.

Every number in the guide is computed here, from ``fixed_income_lab.valuation.bonds`` and the latest stored
Treasury par yield benchmarks (preferred source). The bonds are hypothetical: a benchmark par yield is used as
the market yield for an imaginary bond, which is not an observed security, a quote or a forecast.
Regenerate with ``fixed-income-lab study``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from fixed_income_lab.config import TaxProfile
from fixed_income_lab.market.benchmarks import MarketSnapshot
from fixed_income_lab.market.series import SOURCE_LABELS
from fixed_income_lab.research import ladders as lad
from fixed_income_lab.valuation import bonds

FACE = Decimal(1000)
TWO = Decimal(2)


class MissingReference(LookupError):
    """A required benchmark has no observation; the guide is not built from substitutes."""


@dataclass(frozen=True)
class Ref:
    benchmark_id: str
    label: str
    series_id: str
    source: str
    observation_date: date
    value: Decimal

    def cite(self) -> str:
        return (f"{self.label} {self.value}% ({SOURCE_LABELS.get(self.source, self.source)} series "
                f"{self.series_id}, observed {self.observation_date})")


def _ref(snap: MarketSnapshot, benchmark_id: str) -> Ref:
    b = snap.benchmarks.get(benchmark_id)
    if b is None or b.value is None or b.observation_date is None:
        raise MissingReference(f"no observation for {benchmark_id}; run a refresh first")
    return Ref(benchmark_id, b.spec.label, b.spec.series_id, b.source, b.observation_date, b.value)


def _usd(v: Decimal, signed: bool = False) -> str:
    q = v.quantize(Decimal("0.01"))
    sign = "−" if q < 0 else ("+" if signed and q > 0 else "")
    return f"{sign}${abs(q):,}"


def _p(v: Decimal, places: int = 3) -> str:
    return f"{v.quantize(Decimal(1).scaleb(-places)):f}%"


def _n(v: Decimal, places: int = 3) -> str:
    return f"{v.quantize(Decimal(1).scaleb(-places)):f}"


def realized_annual_return(bond: bonds.Bond, price: Decimal, reinvest_pct: Decimal) -> tuple[Decimal, Decimal]:
    """Horizon value at maturity and annualized realized return (compounded at the coupon frequency) when every
    coupon is reinvested at ``reinvest_pct`` until maturity. Whole-period bonds only (bought on a coupon date)."""
    f = Decimal(bond.frequency)
    n = bond.payment_count
    if bond.first_period_fraction != 1:
        raise ValueError("realized_annual_return needs a whole number of coupon periods")
    r = reinvest_pct / 100 / f
    horizon = sum((bond.coupon_per_period * (1 + r) ** (n - k) for k in range(1, n + 1)), Decimal(0)) + bond.face
    growth = (horizon / price) ** (Decimal(1) / Decimal(n))
    return horizon, (growth - 1) * f * 100


def build_study_guide(snap: MarketSnapshot, generated_at: datetime, cash: lad.CashRate | None = None,
                      profile: TaxProfile | None = None, start: date | None = None,
                      fund_part: list[str] | None = None, credit_part: list[str] | None = None) -> str:
    y2, y10, y30 = _ref(snap, "us_treasury_2y"), _ref(snap, "us_treasury_10y"), _ref(snap, "us_treasury_30y")
    r10 = _ref(snap, "us_treasury_real_10y")
    m3 = _ref(snap, "us_treasury_3m")
    L: list[str] = []
    a = L.append

    a("# Bond study guide — concepts reproduced with the valuation engine")
    a("")
    a(f"_Generated {generated_at.isoformat()} by `fixed-income-lab study` from the local research database. "
      "Every number below is computed by `fixed_income_lab.valuation.bonds`; regenerate to refresh it._")
    a("")
    a("> **Every bond in this guide is hypothetical.** Treasury par yield benchmarks are used only as reference "
      "market yields for imaginary bonds. They are not observed securities, quotes or offers, and the scenarios "
      "are illustrations, not forecasts. Nothing here is a recommendation to buy or sell.")
    a("")
    a("Reference yields used (latest stored observations, preferred source):")
    a("")
    for r in (m3, y2, y10, y30, r10):
        a(f"- {r.cite()}")
    a("")
    a("Conventions: semiannual coupons; yields compounded semiannually (bond-equivalent); prices per $1,000 face; "
      "valued on a coupon date (no accrued interest) unless stated. See the module docstring of "
      "`valuation/bonds.py` for the full list of supported conventions.")
    a("")
    a("**Learning path.** Each stage builds on the previous one; every number is reproducible with the code named.")
    a("")
    a("| Stage | Sections | Concepts | Code to read | Try it |")
    a("|---|---|---|---|---|")
    a("| 1. Bond mathematics | 1–8 | price/yield, coupon vs current yield vs YTM, duration, DV01, convexity, "
      "real yields, reinvestment | `valuation/bonds.py` | `web` → Valuation |")
    a("| 2. Bills, ladders and cash | 9–16 | discount securities, ladders, maturity matching, liquidity, tax timing | "
      "`research/ladders.py`, `research/conventions.py`, `research/taxes.py` | `ladder --examples --apy 4` |")
    a("| 3. Bond funds | 17–27 | NAV vs price, SEC vs distribution yield, total return, constant duration, "
      "rate vs spread risk, municipal tax | `research/fund_performance.py`, `research/fund_tax.py` | `funds compare` |")
    a("| 4. Corporate credit | 28–43 | spreads and OAS, default and recovery, expected loss, credit cycles | "
      "`research/credit.py`, `research/credit_premium.py`, `research/credit_scenarios.py` | `credit premium` |")
    a("")

    # 1. Price / yield inverse relationship
    par10 = bonds.Bond(FACE, y10.value, Decimal(10), 2)
    base = bonds.value(par10, ytm=y10.value)
    a("## 1. Price and yield move in opposite directions")
    a("")
    a(f"A bond's price is the present value of its fixed cash flows. Take a hypothetical 10-year bond with a "
      f"{y10.value}% coupon (equal to the 10Y par yield of {y10.value}%). At that yield it prices at par, "
      f"{_usd(base.clean_price)}. The cash flows are fixed, so a higher discount rate means a lower price:")
    a("")
    a("| Market yield | Clean price | Change |")
    a("|---:|---:|---:|")
    for shift in (-100, 0, 100):
        y = y10.value + Decimal(shift) / 100
        p = bonds.clean_price(par10, y)
        a(f"| {_p(y, 2)} | {_usd(p)} | {_usd(p - base.clean_price, True)} |")
    a("")
    a("```python")
    a("from decimal import Decimal as D")
    a("from fixed_income_lab.valuation import bonds")
    a(f"b = bonds.Bond(D('1000'), D('{y10.value}'), D('10'), 2)")
    a(f"bonds.clean_price(b, D('{y10.value + 1}'))   # {_n(bonds.clean_price(par10, y10.value + 1), 4)}")
    a("```")
    a("")
    a("The changes are not symmetric: the price rises more for a 100 bp fall than it drops for a 100 bp rise. "
      "That asymmetry is convexity (section 6).")
    a("")

    # 2. Coupon vs current yield vs YTM
    c4 = bonds.Bond(FACE, Decimal(4), Decimal(10), 2)
    v4 = bonds.value(c4, ytm=y10.value)
    a("## 2. Coupon rate, current yield and yield to maturity")
    a("")
    a(f"Hypothetical 10-year bond with a 4.00% coupon, valued at the 10Y reference yield of {y10.value}%:")
    a("")
    a("| Measure | Value | What it is |")
    a("|---|---:|---|")
    a(f"| Coupon rate | 4.000% | Contractual: {_usd(c4.annual_coupon)} a year on {_usd(FACE)} face, fixed at issue |")
    a(f"| Clean price | {_usd(v4.clean_price)} | Present value at the market yield |")
    a(f"| Current yield | {_p(v4.current_yield)} | Annual coupon ÷ price = {_usd(c4.annual_coupon)} ÷ "
      f"{_usd(v4.clean_price)}; ignores the pull to par |")
    a(f"| Yield to maturity | {_p(v4.ytm)} | The single discount rate that equates all cash flows to the price "
      "(assumes held to maturity, coupons reinvested at the same rate) |")
    a("")
    back = bonds.yield_from_clean_price(c4, v4.clean_price)
    a(f"Round trip: solving for the yield from {_usd(v4.clean_price)} with `bonds.yield_from_clean_price` gives "
      f"{_n(back, 10)}%. For a discount bond, coupon < current yield < YTM; for a premium bond the order reverses.")
    a("")

    # 3. Premium and discount
    a("## 3. Premium, par and discount bonds")
    a("")
    a(f"Three hypothetical 10-year bonds, all valued at the {y10.value}% reference yield:")
    a("")
    a("| Coupon | Clean price | Status | Current yield |")
    a("|---:|---:|---|---:|")
    for c in (Decimal(3), y10.value, Decimal(6)):
        v = bonds.value(bonds.Bond(FACE, c, Decimal(10), 2), ytm=y10.value)
        a(f"| {_p(c, 2)} | {_usd(v.clean_price)} | {v.premium_discount} | {_p(v.current_yield)} |")
    a("")
    a("Pull to par: if the yield stays unchanged, a premium or discount bond's price converges to face as "
      "maturity approaches. The same 6% bond at the same yield:")
    a("")
    a("| Years remaining | 10 | 5 | 2 | 0.5 |")
    a("|---|---:|---:|---:|---:|")
    a("| Clean price | " + " | ".join(
        _usd(bonds.clean_price(bonds.Bond(FACE, Decimal(6), Decimal(m), 2), y10.value))
        for m in ("10", "5", "2", "0.5")) + " |")
    a("")

    # 4. Duration
    a("## 4. Duration")
    a("")
    a("Macaulay duration is the present-value-weighted average time to the cash flows, in years. Modified "
      "duration = Macaulay ÷ (1 + y/2), and approximates the percentage price change for a 1% (100 bp) yield "
      "change. Hypothetical par bonds at each reference yield, plus a zero-coupon bond:")
    a("")
    a("| Hypothetical bond | Yield | Macaulay (yrs) | Modified | Approx. % change for +100 bp |")
    a("|---|---:|---:|---:|---:|")
    rows = [(f"2-year, {y2.value}% coupon", bonds.Bond(FACE, y2.value, Decimal(2), 2), y2.value),
            (f"10-year, {y10.value}% coupon", par10, y10.value),
            (f"30-year, {y30.value}% coupon", bonds.Bond(FACE, y30.value, Decimal(30), 2), y30.value),
            ("10-year zero coupon", bonds.Bond(FACE, Decimal(0), Decimal(10), 2), y10.value)]
    for name, b, y in rows:
        v = bonds.value(b, ytm=y)
        a(f"| {name} | {_p(y, 2)} | {_n(v.macaulay_duration)} | {_n(v.modified_duration)} | "
          f"−{_p(v.modified_duration, 2)} |")
    a("")
    a("A zero-coupon bond's Macaulay duration equals its maturity: all value arrives at the end. Coupons pull the "
      "weighted average earlier, so coupon bonds have shorter durations than their maturities.")
    a("")

    # 5. DV01
    a("## 5. DV01 (dollar value of a basis point)")
    a("")
    a(f"DV01 is the price change for a 1 bp yield move, by full repricing at ±1 bp. For the hypothetical 10-year "
      f"par bond at {y10.value}%: DV01 = ${_n(base.dv01, 4)} per {_usd(FACE)} face (analytic approximation "
      f"modified duration × price × 0.0001 = ${_n(base.dv01_duration, 4)}).")
    a("")
    a("| Face amount | DV01 | Approx. change for +25 bp |")
    a("|---:|---:|---:|")
    for face in (Decimal(1000), Decimal(10000), Decimal(100000)):
        k = face / FACE
        a(f"| {_usd(face)} | {_usd(base.dv01 * k)} | {_usd(-base.dv01 * k * 25, True)} |")
    a("")
    a("DV01 scales linearly with face amount, so a position's rate sensitivity can be summed in dollars.")
    a("")

    # 6. Convexity
    scen = bonds.scenarios(base)
    a("## 6. Convexity")
    a("")
    a(f"Duration is a straight-line approximation of a curved price/yield relationship. Convexity "
      f"({_n(base.convexity, 2)} years² for the 10-year par bond) measures the curvature. Full repricing versus "
      "the approximations, for instantaneous parallel shifts (hypothetical, not forecasts):")
    a("")
    a("| Shift | Full repricing | Duration only | Duration + convexity |")
    a("|---:|---:|---:|---:|")
    for s in scen:
        if s.price_change is None:
            continue
        a(f"| {s.shift_bps:+d} bp | {_usd(s.price_change, True)} | {_usd(s.duration_estimate, True)} | "
          f"{_usd(s.duration_convexity_estimate, True)} |")
    a("")
    a("Duration alone understates gains when yields fall and overstates losses when they rise. The error grows "
      "with the size of the move; adding the convexity term closes most of it.")
    a("")

    # 7. Nominal vs real
    breakeven = y10.value - r10.value
    exact = ((1 + y10.value / 200) / (1 + r10.value / 200) - 1) * 200
    real_bond = bonds.Bond(FACE, r10.value, Decimal(10), 2)
    rv = bonds.value(real_bond, ytm=r10.value)
    a("## 7. Nominal and real yields")
    a("")
    a(f"Nominal Treasuries pay fixed dollars. TIPS pay a real yield on inflation-adjusted principal. "
      f"With the 10Y nominal par yield at {y10.value}% and the 10Y real par yield at {r10.value}%:")
    a("")
    a(f"- Breakeven inflation proxy (simple difference) = {y10.value}% − {r10.value}% = **{_p(breakeven, 2)}**.")
    a(f"- Fisher form on a semiannual basis: ((1 + {y10.value}%/2) ÷ (1 + {r10.value}%/2) − 1) × 2 = "
      f"{_p(exact, 3)}.")
    a("- It is a proxy: it includes inflation risk and liquidity premiums, and it is not a forecast of inflation.")
    a("")
    a(f"A hypothetical 10-year real bond with a {r10.value}% coupon priced at its real yield has a modified "
      f"duration of {_n(rv.modified_duration)} versus {_n(base.modified_duration)} for the nominal par bond. "
      "Lower yields mean longer duration. The engine prices real cash flows only; it does not model CPI indexation.")
    a("")

    # 8. Reinvestment risk
    a("## 8. Reinvestment risk")
    a("")
    a(f"Yield to maturity assumes every coupon is reinvested at the YTM. Buy the hypothetical 10-year par bond at "
      f"{_usd(base.clean_price)} and hold to maturity. The contractual cash flows ({_usd(base.total_coupons)} in "
      f"coupons plus {_usd(base.total_principal)} principal) are fixed. The realized return depends on the "
      "reinvestment rate:")
    a("")
    a("| Coupons reinvested at | Value at maturity | Realized annual return |")
    a("|---:|---:|---:|")
    for shift in (-200, 0, 200):
        rr = y10.value + Decimal(shift) / 100
        horizon, ret = realized_annual_return(par10, base.clean_price, rr)
        a(f"| {_p(rr, 2)} | {_usd(horizon)} | {_p(ret, 3)} |")
    a("")
    a("Reinvestment risk and price risk offset each other. Falling rates lift a bond's price but lower the "
      "income from reinvested coupons; rising rates do the reverse. A zero-coupon bond held to maturity has no "
      "reinvestment risk. Cash and bill rollovers carry the most: every maturity is reinvested at whatever "
      f"rate prevails then. The 3M reference yield today is {m3.value}%.")
    a("")
    if cash is not None and profile is not None:
        L += bills_and_ladders(snap, cash, profile, start or generated_at.date())
    if fund_part:
        L += fund_part
    if credit_part:
        L += credit_part
    a("---")
    a("")
    a("Regenerate: `uv run fixed-income-lab study` computes this guide from your own database (writes "
      "`reports/study/`). The committed `docs/study-guide.md` is computed from the synthetic demo database so it "
      "contains no third-party data: `uv run fixed-income-lab demo --end 2026-12-24`, then "
      "`FIL_DB_PATH=data/demo/fixed_income_lab.sqlite uv run fixed-income-lab study --omit-licensed "
      "--out docs/study-guide.md` (`--omit-licensed` also leaves out values labelled as ICE BofA or Moody's).")
    return "\n".join(L) + "\n"


def bills_and_ladders(snap: MarketSnapshot, cash: lad.CashRate, profile: TaxProfile, start: date) -> list[str]:
    """Sections 9-16: Treasury bills, ladders, reinvestment, maturity matching, liquidity, cash vs bills, tax
    conventions and the opportunity cost of liquidity. Every number comes from research/ladders.py."""
    yields = lad.term_yields(snap)
    missing = [t.label for k, t in lad.TERMS.items() if yields[k].value is None]
    if missing:
        raise MissingReference(f"no observation for {', '.join(missing)} bill benchmarks; run a refresh first")
    rates = lad.tax_rates(profile)
    y3 = yields["3m"]
    cap = Decimal(10000)  # hypothetical round amount
    L: list[str] = []
    a = L.append
    a("## 9. Treasury bills are discount securities")
    a("")
    a("A bill pays no coupon. You pay less than face value and receive face value at maturity; the "
      "difference is the interest. Benchmark yields are quoted on a bond-equivalent (investment rate) basis. "
      "Treasury's auction results also quote the bank discount rate, which uses face value and a 360-day year. "
      f"Modeled prices from the latest benchmarks (hypothetical bills, not auction results; cash APY reference: "
      f"{cash.apy}% from {cash.label} [{cash.verification}]):")
    a("")
    a("| Benchmark | Modeled bill | Days | Yield (BEY) | Price per 100 | Cost of $10,000 face | Interest | "
      "Bank discount rate | Effective annual |")
    a("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for ty in yields.values():
        t = ty.term
        p = lad.bill_price_per_100(ty.value, t.days)
        eay = ((100 / p) ** (Decimal(365) / Decimal(t.days)) - 1) * 100
        a(f"| {t.label} ({ty.series_id}, {ty.observation_date}) | {t.bill} | {t.days} | {_p(ty.value, 2)} | "
          f"{_n(p, 4)} | {_usd(p * 100)} | {_usd(10000 - p * 100)} | {_p(lad.bank_discount_rate(p, t.days))} | "
          f"{_p(eay)} |")
    a("")
    a("The bank discount rate is always below the investment rate because it divides by face value, not price, "
      "and uses 360 days. The effective annual yield assumes repeated rollover at the same yield, which is never "
      "guaranteed. Formula: price = 100 / (1 + y × days/365) up to 182 days (with a half-year compounding step "
      "beyond), see `research/ladders.py`.")
    a("")

    quarter = cap / 4
    cfg = lad.BuilderConfig(capital=cap, cash_usd=quarter, single_term="3m", horizon_months=12,
                            custom=(("3m", quarter), ("6m", quarter), ("12m", quarter)))
    comp = lad.compare(cfg, yields, cash, profile, start, [lad.Requirement("Example trip", Decimal(5000),
                                                                          lad.add_months(start, 5),
                                                                          "research_example")])
    ladder = comp.results["equal_ladder"]
    a("## 10. Treasury ladders")
    a("")
    a(f"A ladder splits capital across maturities so that money comes due at regular intervals. A hypothetical "
      f"{_usd(cap)} split equally across the six bill terms, bought on {start}:")
    a("")
    a("| Bill | Cost | Modeled maturity | Modeled proceeds |")
    a("|---|---:|---|---:|")
    for t in (t for t in ladder.tranches if t.initial):
        a(f"| {t.term.bill} at {_p(t.yield_pct, 2)} | {_usd(t.cost)} | {t.maturity_date} | {_usd(t.face)} |")
    a("")
    a(f"Weighted average maturity: {_n(ladder.wam_days_invested, 0)} days. Rolling each rung into the same term "
      f"produces {ladder.reinvested_count} reinvestments in 12 months. Capital available without selling early, "
      "assuming rolling stops at a rung's last maturity before the date. These amounts are gross (pre-tax) and "
      "include the interest earned by rolled bills, so they exceed the sum of the first-maturity proceeds above "
      "(for example, by the second date the 4-week rung has matured three times):")
    a("")
    a("| Date | " + " | ".join(str(d) for d in comp.checkpoints) + " |")
    a("|---|" + "---:|" * len(comp.checkpoints))
    a("| Accessible | " + " | ".join(_usd(ladder.snapshots[d].accessible_if_rolling_stopped)
                                    for d in comp.checkpoints) + " |")
    a("")

    a("## 11. Reinvestment risk in bill strategies")
    a("")
    a("Short bills lock a yield only until they mature. Every roll is a new purchase at whatever yield then "
      "prevails. Hypothetical parallel shifts applied to every purchase after the initial allocation (after-tax "
      "income over 12 months; illustrations, not forecasts):")
    a("")
    ids = ["cash_only", "single_3m", "equal_ladder"]
    a("| Shift | " + " | ".join(comp.results[i].spec.label for i in ids) + " |")
    a("|---:|" + "---:|" * len(ids))
    for row in comp.scenarios:
        if row.shift_bps in (-200, -100, 0, 100, 200):
            a(f"| {row.shift_bps:+d} bp | " + " | ".join(_usd(row.results[i].after_tax_income) for i in ids) + " |")
    a("")
    a(f"Income earned at rates not fixed on day one: cash {_n(comp.results['cash_only'].variable_rate_income_share, 0)}"
      f"%, 3M rolling {_n(comp.results['single_3m'].variable_rate_income_share, 0)}%, ladder "
      f"{_n(ladder.variable_rate_income_share, 0)}%. Longer rungs fix more of the year's income in advance and "
      "leave less to future rates, in both directions. The cash APY is assumed to move with Treasury yields here.")
    a("")

    a("## 12. Maturity matching")
    a("")
    a("Match maturities to the dates money is needed, not only to the highest yield. Hypothetical requirement: "
      f"$5,000 on {lad.add_months(start, 5)}:")
    a("")
    a("| Strategy | Accessible by the date | Shortfall | Still invested | Early sale needed? |")
    a("|---|---:|---:|---:|---|")
    for sid in ("cash_only", "single_3m", "equal_ladder", "custom_ladder"):
        m = comp.matches[sid][0]
        a(f"| {comp.results[sid].spec.label} | {_usd(m.accessible_if_rolling_stopped)} | {_usd(m.shortfall)} | "
          f"{_usd(m.locked)} | {'yes' if m.depends_on_early_liquidation else 'no'} |")
    a("")
    a("A single 12-month bill bought today would leave nothing accessible before it matures. "
      f"In the ladder, {_usd(ladder.snapshots[comp.checkpoints[0]].accessible_if_rolling_stopped)} is available "
      "after one month. Withdrawals are not simulated, and each requirement here is checked on its own.")
    a("")

    six = yields["6m"]
    p0 = lad.bill_price_per_100(six.value, 182)
    p_hold = lad.bill_price_per_100(six.value, 152)  # same pricing formula as the shifted cases
    p_sell = lad.bill_price_per_100(six.value + 1, 152)
    a("## 13. Liquidity risk: holding to maturity versus selling early")
    a("")
    a(f"A hypothetical 26-week bill bought at {_p(six.value, 2)} costs {_n(p0, 4)} per 100. Held to maturity it "
      "pays 100, whatever happens to rates. If it must be sold after 30 days:")
    a("")
    a("| Case | Price per 100 after 30 days | Versus a sale at unchanged yield |")
    a("|---|---:|---:|")
    a(f"| Yields unchanged, sold with 152 days left | {_n(p_hold, 4)} | — |")
    a(f"| Yields +100 bp, sold with 152 days left | {_n(p_sell, 4)} | {_n(p_sell - p_hold, 4)} |")
    a(f"| Yields −100 bp, sold with 152 days left | {_n(lad.bill_price_per_100(six.value - 1, 152), 4)} | "
      f"{_n(lad.bill_price_per_100(six.value - 1, 152) - p_hold, 4)} |")
    a("")
    a("Short bills have small price sensitivity, but a sale also costs the bid/ask spread and is subject to "
      "market conditions. TreasuryDirect holdings cannot be sold directly; they must first be transferred to a "
      "brokerage. The ladder engine does not model early sales and flags any requirement that depends on one.")
    a("")

    at_bill = comp.results["single_3m"]
    cash_needed = (1 - rates.treasury / 100) / (1 - rates.cash / 100)
    bill_eay = ((100 / lad.bill_price_per_100(y3.value, 91)) ** (Decimal(365) / Decimal(91)) - 1) * 100
    a("## 14. Cash versus short-duration debt")
    a("")
    a(f"Bank interest is taxed at every level ({_p(rates.cash)}); Treasury interest is exempt from state and "
      f"local tax ({_p(rates.treasury)} under the {profile.status} profile). Over 12 months on {_usd(cap)}:")
    a("")
    a("| | Pre-tax | After-tax income | After-tax annualized | Access |")
    a("|---|---:|---:|---:|---|")
    a(f"| Cash at {cash.apy}% APY | {_usd(comp.results['cash_only'].gross_income)} | "
      f"{_usd(comp.results['cash_only'].after_tax_income)} | {_p(comp.results['cash_only'].after_tax_annualized)} | "
      "same day to a few days |")
    a(f"| 13-week bills rolled at {_p(y3.value, 2)} | {_usd(at_bill.gross_income)} | {_usd(at_bill.after_tax_income)} "
      f"| {_p(at_bill.after_tax_annualized)} | at each maturity, or by sale at market price |")
    a("")
    a(f"Cash APY needed to match the 13-week bill after tax: {_p(bill_eay * cash_needed)} "
      f"(= bill effective yield {_p(bill_eay)} × (1 − {_p(rates.treasury)}) ÷ (1 − {_p(rates.cash)})). "
      "Cash wins on access and simplicity; bills win on tax treatment at these rates. Bank rates are variable.")
    a("")

    tm = comp.tax_modes
    a("## 15. Tax timing and compounding conventions")
    a("")
    a(f"Three ways to treat interest for the same strategy ({comp.results[comp.tax_mode_strategy].spec.label}):")
    a("")
    a("| Convention | Gross income | Estimated tax | After-tax income |")
    a("|---|---:|---:|---:|")
    for m, r in tm.items():
        a(f"| {lad.REINVESTMENT_MODES[m]} | {_usd(r.gross_income)} | {_usd(r.tax)} | {_usd(r.after_tax_income)} |")
    a("")
    a("Gross compounding earns interest on money that will later go to taxes; setting the tax aside at each "
      "maturity gives up that compounding; withdrawing interest gives up all compounding. Your actual tax is "
      "paid through withholding and estimated payments on their own schedule, not at each bill maturity.")
    a("")

    cl, el = comp.results["cash_and_ladder"], comp.results["equal_ladder"]
    a("## 16. The opportunity cost of preserving capital")
    a("")
    a(f"Keeping {_usd(quarter)} immediately available (cash + ladder) instead of a fully invested ladder changes "
      f"modeled after-tax income by {_usd(cl.after_tax_income - el.after_tax_income, True)} over 12 months, "
      f"while raising day-one access from $0.00 to {_usd(cl.spec.cash_usd)}. Cash-only versus the ladder: "
      f"{_usd(comp.results['cash_only'].after_tax_income - el.after_tax_income, True)}. These are the prices of "
      "liquidity under these assumptions, not a verdict. The value of immediate access depends on what the "
      "money is for. Comparing against risk assets is outside this toolkit's scope.")
    a("")
    return L
