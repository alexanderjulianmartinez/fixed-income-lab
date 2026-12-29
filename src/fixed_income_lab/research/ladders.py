"""Capital maturity research: hypothetical Treasury bill ladders, cash, reinvestment scenarios and capital
requirement matching. Deterministic, Decimal end to end.

Everything here is a MODEL built on Treasury par yield benchmarks. Benchmarks are not executable bill quotes;
modeled maturity dates, prices and proceeds are estimates, not security-level pricing.

Conventions
-----------
* Terms map each benchmark to the nearest regular Treasury bill: 1M -> 4-week (28 days), 2M -> 8-week (56),
  3M -> 13-week (91), 4M -> 17-week (119), 6M -> 26-week (182), 12M -> 52-week (364). Modeled maturity =
  purchase date + term days (no weekday, holiday or auction-calendar adjustment).
* The benchmark yield is treated as the bill's bond-equivalent yield (investment rate) y. Modeled price per
  100 face inverts Treasury's investment-rate definition exactly:
      days <= 182:  P = 100 / (1 + y * days/365)
      days  > 182:  P = 100 / ((1 + y/2) * (1 + y * (days/365 - 1/2)))
  Face bought = cost x 100 / P (fractional face; real bills trade in $100 increments). Proceeds at maturity =
  face. Interest = face - cost (the discount).
* Cash earns its APY compounded daily: growth over d days = (1 + APY)^(d/365). Interest is credited at monthly
  anniversaries of the start date, whenever cash receives proceeds, at the scenario effective date and at the
  horizon end.
* Rolling: a maturing bill is reinvested on its maturity date in the same term at the yield for that date
  (benchmark + scenario shift). Non-rolling: proceeds move to cash. A bill whose term extends past the horizon
  is still bought; at the horizon it is valued by constant-yield accretion at its purchase yield
  (hold-to-maturity basis, not a market price).
* Scenarios shift Treasury yields by a fixed number of basis points for purchases on or after the effective
  date, excluding the initial allocation. Contractual proceeds of bills already bought never change.
  Optionally the cash APY moves by the same amount from the effective date (an assumption: 100% pass-through).
  Shifted yields are floored at zero.
* Taxes use the existing marginal-rate model: Treasury interest at the direct-Treasury rate (federal + NIIT),
  cash interest at the fully taxable rate. Three reinvestment conventions:
      gross_reinvested       all interest stays invested; tax is estimated on total interest at the horizon.
      after_tax_reinvested   at each maturity / cash credit, the estimated tax on that interest is set aside
                             (0%, not reinvested) and only the rest is reinvested. This is a modeling
                             convention, not the actual tax payment schedule.
      interest_distributed   only principal is reinvested; interest is paid out and held at 0%.
* Income over the horizon = growth in total value (cash + set-aside amounts + accreted bills) and equals
  Treasury interest + cash interest. Annualized returns are effective annual: (1 + income/capital)^(365/days) - 1.
* Capital availability at a date: accessible = cash (incl. uncredited interest) + set-aside + distributed;
  "rollable" = cost of open bills bought after the start (proceeds you could keep by not rolling at their last
  maturity before the date); "locked" = the rest of the open bills, which would need an early sale. Early-sale
  prices are not modeled: selling before maturity happens at market prices, never guaranteed at par.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

from fixed_income_lab.config import Settings, TaxProfile
from fixed_income_lab.decimals import CENT, D, to_str
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import MarketSnapshot
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import taxes as tx

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
DAYS_PER_YEAR = Decimal(365)

GROSS = "gross_reinvested"
AFTER_TAX = "after_tax_reinvested"
DISTRIBUTED = "interest_distributed"
REINVESTMENT_MODES = {
    GROSS: "Gross compounding, tax estimated at the horizon",
    AFTER_TAX: "Reinvest after-tax proceeds (estimated tax set aside at each maturity)",
    DISTRIBUTED: "Interest not reinvested (paid out, held at 0%)",
}
DEFAULT_SHIFTS_BPS = (-200, -100, -50, 0, 50, 100, 200)

HYPOTHETICAL_NOTE = ("Hypothetical model built on Treasury par yield benchmarks, not executable bill quotes. "
                     "Maturity dates, prices and proceeds are modeled estimates. Scenarios are illustrations, "
                     "not forecasts. Not a recommendation.")
EARLY_SALE_NOTE = ("Early liquidation is not modeled: bills sold before maturity get the market price at that "
                   "time (not guaranteed par), less any bid/ask spread. Unquantified risk.")
LIMITATIONS = (
    "Benchmark par yields stand in for auction results; actual bills are priced by auction and trade at "
    "market prices.",
    "Maturity dates are purchase date + nominal bill term, without Thursday settlement, holiday or auction "
    "calendar adjustment.",
    "Fractional face amounts; real bills are sold in $100 increments.",
    "Bank APY is variable; the model holds it fixed unless a scenario moves it.",
    "Tax figures use the marginal-rate model and the configured (possibly illustrative) profile; they are not "
    "a tax liability or payment schedule.",
    EARLY_SALE_NOTE,
    "Withdrawals for capital requirements are not simulated; requirements are compared with modeled "
    "availability.",
)


# ------------------------------------------------------------------------------------------------ terms

@dataclass(frozen=True)
class Term:
    key: str
    label: str
    benchmark_id: str
    days: int
    bill: str


TERMS: dict[str, Term] = {t.key: t for t in (
    Term("1m", "1M", "us_treasury_1m", 28, "4-week bill"),
    Term("2m", "2M", "us_treasury_2m", 56, "8-week bill"),
    Term("3m", "3M", "us_treasury_3m", 91, "13-week bill"),
    Term("4m", "4M", "us_treasury_4m", 119, "17-week bill"),
    Term("6m", "6M", "us_treasury_6m", 182, "26-week bill"),
    Term("12m", "12M", "us_treasury_1y", 364, "52-week bill"),
)}


@dataclass(frozen=True)
class TermYield:
    term: Term
    value: Decimal | None  # percent, bond-equivalent basis
    series_id: str | None
    source: str | None
    observation_date: date | None
    freshness: str


def term_yields(snapshot: MarketSnapshot) -> dict[str, TermYield]:
    out = {}
    for key, term in TERMS.items():
        b = snapshot.benchmarks.get(term.benchmark_id)
        if b is None:
            out[key] = TermYield(term, None, None, None, None, fr.MISSING)
        else:
            out[key] = TermYield(term, b.value, b.spec.series_id, b.source, b.observation_date, b.freshness.status)
    return out


def override_yields(yields: dict[str, TermYield], overrides: dict[str, Decimal]) -> dict[str, TermYield]:
    """Replace benchmark yields with user-entered what-if yields (labelled as such)."""
    out = dict(yields)
    for key, value in overrides.items():
        out[key] = replace(yields[key], value=value, series_id="user_override", source="USER_INPUT",
                           freshness=fr.CURRENT)
    return out


# --------------------------------------------------------------------------------------- bill arithmetic

def bill_price_per_100(bey_pct: Decimal, days: int) -> Decimal:
    y = D(bey_pct) / HUNDRED
    t = Decimal(days) / DAYS_PER_YEAR
    if days <= 182:
        return HUNDRED / (ONE + y * t)
    return HUNDRED / ((ONE + y / 2) * (ONE + y * (t - Decimal("0.5"))))


# Simplification: Treasury's investment-rate definition uses a 366-day year when the year following the issue date
# contains February 29; this model always uses 365 (about 0.01 per 100, ~1 bp of yield, on a 52-week bill).


def bey_from_price(price_per_100: Decimal, days: int) -> Decimal:
    """Treasury investment rate (bond-equivalent yield, percent) from a price per 100."""
    p = D(price_per_100)
    t = Decimal(days) / DAYS_PER_YEAR
    if days <= 182:
        return (HUNDRED / p - ONE) / t * HUNDRED
    a = 2 * t - ONE
    return (-2 * t + 2 * (t * t - a * (ONE - HUNDRED / p)).sqrt()) / a * HUNDRED


def bank_discount_rate(price_per_100: Decimal, days: int) -> Decimal:
    """Bank discount rate (percent): face-value basis, 360-day year."""
    return (HUNDRED - D(price_per_100)) / HUNDRED * Decimal(360) / Decimal(days) * HUNDRED


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _growth(apy_pct: Decimal, days: int) -> Decimal:
    if days <= 0:
        return ONE
    return (ONE + apy_pct / HUNDRED) ** (Decimal(days) / DAYS_PER_YEAR)


def annualized(income: Decimal, capital: Decimal, days: int) -> Decimal | None:
    if capital <= 0 or days <= 0:
        return None
    return ((ONE + income / capital) ** (DAYS_PER_YEAR / Decimal(days)) - ONE) * HUNDRED


# ------------------------------------------------------------------------------------------ cash, taxes

@dataclass(frozen=True)
class CashRate:
    apy: Decimal  # percent, effective annual
    label: str
    verification: str
    observation_date: date | None = None
    source_reference: str | None = None


def default_cash_rate(conn: sqlite3.Connection, fallback_apy: Decimal | None = None) -> CashRate | None:
    """Latest APY-quoted rate of a personal holding, else of any recorded product, else the configured fallback.
    The rate's verification status travels with it (e.g. user_reported_unconfirmed)."""
    from fixed_income_lab.research import cash as cash_mod

    meta = cash_mod.products(conn)
    rows = [r for r in cash_mod.latest_by_product(conn) if r["yield_convention"] in (cv.BANK_APY, cv.EFFECTIVE_ANNUAL)]

    def role(r):
        m = meta.get((r["provider"], r["product_name"]))
        return m["role"] if m else "external_comparison"

    rows = [r for r in rows if role(r) != "acceptance_test" and r["verification_status"] != "acceptance_test"]
    personal = [r for r in rows if role(r) == "personal_holding"]
    pick = max(personal, key=lambda r: r["observation_date"]) if personal else (
        max(rows, key=lambda r: r["observation_date"]) if rows else None)
    if pick is not None:
        return CashRate(Decimal(pick["published_yield"]), f"{pick['provider']} {pick['product_name']}",
                        pick["verification_status"], date.fromisoformat(pick["observation_date"]),
                        pick["source_reference"])
    if fallback_apy is not None:
        return CashRate(fallback_apy, "configured fallback APY", "assumption")
    return None


@dataclass(frozen=True)
class TaxRates:
    treasury: Decimal  # percent
    cash: Decimal
    treasury_formula: str
    cash_formula: str


def tax_rates(profile: TaxProfile) -> TaxRates:
    ft = tx.fractions_for(tx.DIRECT_TREASURY, profile)
    fc = tx.fractions_for(tx.BANK_DEPOSIT, profile)
    return TaxRates(tx.effective_tax_rate(profile, ft), tx.effective_tax_rate(profile, fc),
                    tx.rate_formula(profile, ft), tx.rate_formula(profile, fc))


# ---------------------------------------------------------------------------------------- model objects

@dataclass(frozen=True)
class ModelInputs:
    start: date
    horizon_months: int
    cash: CashRate
    profile: TaxProfile
    reinvestment: str = GROSS
    shift_bps: int = 0
    effective_date: date | None = None  # default: start (initial allocation always uses current yields)
    cash_follows_shift: bool = True

    def __post_init__(self) -> None:
        if self.reinvestment not in REINVESTMENT_MODES:
            raise ValueError(f"unknown reinvestment mode {self.reinvestment!r}")
        if not 1 <= self.horizon_months <= 120:
            raise ValueError("horizon must be 1-120 months")

    @property
    def horizon_end(self) -> date:
        return add_months(self.start, self.horizon_months)

    @property
    def effective(self) -> date:
        return self.effective_date or self.start


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    label: str
    kind: str  # cash_only | single_maturity | equal_ladder | custom_ladder | cash_and_ladder
    cash_usd: Decimal
    allocations: tuple[tuple[str, Decimal], ...]
    rolling: bool
    note: str = ""

    @property
    def capital(self) -> Decimal:
        return self.cash_usd + sum((a for _, a in self.allocations), ZERO)

    @property
    def invested(self) -> Decimal:
        return sum((a for _, a in self.allocations), ZERO)


@dataclass
class Tranche:
    chain: int
    term: Term
    purchase_date: date
    maturity_date: date
    yield_pct: Decimal
    shift_bps: int
    price_per_100: Decimal
    cost: Decimal
    face: Decimal
    initial: bool
    yield_series: str | None
    yield_source: str | None
    yield_observation_date: date | None
    floored: bool = False

    @property
    def interest(self) -> Decimal:
        return self.face - self.cost

    def value_at(self, d: date) -> Decimal:
        """Constant-yield accretion at the purchase yield (hold-to-maturity basis, not a market price)."""
        if d >= self.maturity_date:
            return self.face
        if d <= self.purchase_date:
            return self.cost
        elapsed = Decimal((d - self.purchase_date).days) / Decimal(self.term.days)
        return self.cost * (self.face / self.cost) ** elapsed


@dataclass(frozen=True)
class Event:
    date: date
    kind: str  # purchase | maturity | reinvested | to_cash
    amount: Decimal
    term: str | None
    detail: str


@dataclass(frozen=True)
class Availability:
    date: date
    cash: Decimal  # accessible cash including uncredited interest
    set_aside: Decimal  # estimated tax set aside (after_tax_reinvested)
    distributed: Decimal  # interest paid out (interest_distributed)
    invested: Decimal  # accreted value of open bills
    rollable: Decimal  # cost of open bills bought after the start
    initial_open: Decimal  # accreted value of open initial bills

    @property
    def accessible(self) -> Decimal:
        return self.cash + self.set_aside + self.distributed

    @property
    def accessible_if_rolling_stopped(self) -> Decimal:
        return self.accessible + self.rollable

    @property
    def locked(self) -> Decimal:
        return self.invested - self.rollable

    @property
    def total(self) -> Decimal:
        return self.accessible + self.invested


@dataclass
class StrategyResult:
    spec: StrategySpec
    inputs: ModelInputs
    unavailable: str | None = None
    warnings: list[str] = field(default_factory=list)
    tranches: list[Tranche] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    snapshots: dict[date, Availability] = field(default_factory=dict)
    treasury_interest: Decimal = ZERO  # realized + accrued on bills open at the horizon
    treasury_interest_accrued: Decimal = ZERO
    cash_interest: Decimal = ZERO
    locked_interest: Decimal = ZERO  # interest from the initial allocation (rate fixed at the start)
    reinvested_count: int = 0
    reinvested_amount: Decimal = ZERO
    treasury_tax: Decimal = ZERO
    cash_tax: Decimal = ZERO
    wam_days_invested: Decimal | None = None
    wam_days_total: Decimal | None = None
    mtm_plus_100bp: Decimal = ZERO

    @property
    def ok(self) -> bool:
        return self.unavailable is None

    @property
    def horizon(self) -> Availability:
        return self.snapshots[self.inputs.horizon_end]

    @property
    def days(self) -> int:
        return (self.inputs.horizon_end - self.inputs.start).days

    @property
    def gross_income(self) -> Decimal:
        return self.treasury_interest + self.cash_interest

    @property
    def tax(self) -> Decimal:
        return self.treasury_tax + self.cash_tax

    @property
    def after_tax_income(self) -> Decimal:
        return self.gross_income - self.tax

    @property
    def gross_annualized(self) -> Decimal | None:
        return annualized(self.gross_income, self.spec.capital, self.days)

    @property
    def after_tax_annualized(self) -> Decimal | None:
        return annualized(self.after_tax_income, self.spec.capital, self.days)

    @property
    def variable_rate_income_share(self) -> Decimal | None:
        """Share of gross income earned at rates not fixed at the start (reinvestments and cash)."""
        g = self.gross_income
        return (g - self.locked_interest) / g * HUNDRED if g > 0 else None

    @property
    def first_maturity(self) -> date | None:
        return min((t.maturity_date for t in self.tranches if t.initial), default=None)


# ------------------------------------------------------------------------------------------- simulation

def _yield_for(ty: TermYield, d: date, initial: bool, inp: ModelInputs) -> tuple[Decimal, int, bool]:
    base = ty.value
    assert base is not None
    if initial or inp.shift_bps == 0 or d < inp.effective:
        return base, 0, False
    shifted = base + Decimal(inp.shift_bps) / HUNDRED
    return (max(shifted, ZERO), inp.shift_bps, shifted < 0)


def _cash_rate_at(d: date, inp: ModelInputs) -> Decimal:
    apy = inp.cash.apy
    if inp.cash_follows_shift and inp.shift_bps and d >= inp.effective:
        apy = max(apy + Decimal(inp.shift_bps) / HUNDRED, ZERO)
    return apy


def simulate(spec: StrategySpec, yields: dict[str, TermYield], inp: ModelInputs,
             snapshot_dates: tuple[date, ...] = ()) -> StrategyResult:
    res = StrategyResult(spec, inp)
    used = [k for k, a in spec.allocations if a > 0]
    missing = [TERMS[k].label for k in used if yields.get(k) is None or yields[k].value is None]
    if missing:
        res.unavailable = (f"no benchmark observation for {', '.join(missing)}: strategy not modeled "
                           "(no substitute or interpolated yields)")
        return res
    for k in used:
        if yields[k].freshness != fr.CURRENT:
            res.warnings.append(f"{TERMS[k].label} benchmark is {yields[k].freshness} "
                                f"(observed {yields[k].observation_date})")
    rates = tax_rates(inp.profile)
    end = inp.horizon_end
    st = {"cash": spec.cash_usd, "set_aside": ZERO, "distributed": ZERO, "last_credit": inp.start}
    open_bills: list[Tranche] = []

    def buy(key: str, amount: Decimal, d: date, initial: bool, chain: int) -> None:
        ty = yields[key]
        y, shift, floored = _yield_for(ty, d, initial, inp)
        price = bill_price_per_100(y, ty.term.days)
        t = Tranche(chain, ty.term, d, d + timedelta(days=ty.term.days), y, shift, price, amount,
                    amount * HUNDRED / price, initial, ty.series_id, ty.source, ty.observation_date, floored)
        open_bills.append(t)
        res.tranches.append(t)
        if floored:
            res.warnings.append(f"{ty.term.label} scenario yield floored at 0% on {d}")

    def credit(d: date) -> None:
        days = (d - st["last_credit"]).days
        if days <= 0:
            return
        interest = st["cash"] * (_growth(_cash_rate_at(st["last_credit"], inp), days) - ONE)
        res.cash_interest += interest
        if inp.reinvestment == GROSS:
            st["cash"] += interest
        elif inp.reinvestment == AFTER_TAX:
            tax = interest * rates.cash / HUNDRED
            st["set_aside"] += tax
            st["cash"] += interest - tax
        else:
            st["distributed"] += interest
        st["last_credit"] = d

    def snapshot(d: date) -> Availability:
        uncredited = st["cash"] * (_growth(_cash_rate_at(st["last_credit"], inp), (d - st["last_credit"]).days)
                                   - ONE)
        invested = sum((t.value_at(d) for t in open_bills), ZERO)
        rollable = sum((t.cost for t in open_bills if not t.initial), ZERO)
        initial_open = sum((t.value_at(d) for t in open_bills if t.initial), ZERO)
        return Availability(d, st["cash"] + uncredited, st["set_aside"], st["distributed"], invested, rollable,
                            initial_open)

    def mature(t: Tranche, d: date) -> None:
        interest = t.interest
        res.treasury_interest += interest
        if t.initial:
            res.locked_interest += interest
        res.events.append(Event(d, "maturity", t.face, t.term.key, f"{t.term.bill} bought {t.purchase_date}"))
        if inp.reinvestment == GROSS:
            amount = t.face
        elif inp.reinvestment == AFTER_TAX:
            tax = interest * rates.treasury / HUNDRED
            st["set_aside"] += tax
            amount = t.face - tax
        else:
            st["distributed"] += interest
            amount = t.cost
        if spec.rolling and d < end:
            buy(t.term.key, amount, d, False, t.chain)
            res.reinvested_count += 1
            res.reinvested_amount += amount
            res.events.append(Event(d, "reinvested", amount, t.term.key, f"rolled into a new {t.term.bill}"))
        else:
            credit(d)
            st["cash"] += amount
            res.events.append(Event(d, "to_cash", amount, t.term.key, "proceeds to cash"))

    for chain, (key, amount) in enumerate(spec.allocations):
        if amount > 0:
            buy(key, amount, inp.start, True, chain)
            res.events.append(Event(inp.start, "purchase", amount, key, f"initial {TERMS[key].bill}"))
    res.snapshots[inp.start] = snapshot(inp.start)

    credit_points = sorted({add_months(inp.start, k) for k in range(1, inp.horizon_months + 1)}
                           | {inp.effective, end})
    credit_points = [p for p in credit_points if inp.start < p <= end]
    snap_points = sorted({p for p in snapshot_dates if inp.start < p <= end}
                         | {add_months(inp.start, k) for k in range(1, inp.horizon_months + 1)} | {end})
    while True:
        candidates = [t.maturity_date for t in open_bills if t.maturity_date <= end]
        candidates += credit_points[:1] + snap_points[:1]
        if not candidates:
            break
        d = min(candidates)
        if credit_points and credit_points[0] == d:
            credit(d)
            credit_points.pop(0)
        for t in sorted((t for t in open_bills if t.maturity_date == d), key=lambda t: t.chain):
            open_bills.remove(t)
            mature(t, d)
        if snap_points and snap_points[0] == d:
            res.snapshots[d] = snapshot(d)
            snap_points.pop(0)

    for t in open_bills:  # still outstanding at the horizon: accreted, not sold
        accrued = t.value_at(end) - t.cost
        res.treasury_interest += accrued
        res.treasury_interest_accrued += accrued
        if t.initial:
            res.locked_interest += accrued
    res.treasury_tax = res.treasury_interest * rates.treasury / HUNDRED
    res.cash_tax = res.cash_interest * rates.cash / HUNDRED

    initial = [t for t in res.tranches if t.initial]
    if initial:
        inv = sum((t.cost for t in initial), ZERO)
        res.wam_days_invested = sum((t.cost * t.term.days for t in initial), ZERO) / inv
    if spec.capital > 0:
        res.wam_days_total = sum((t.cost * t.term.days for t in initial), ZERO) / spec.capital
    res.mtm_plus_100bp = sum((t.cost * (bill_price_per_100(t.yield_pct + ONE, t.term.days) / t.price_per_100 - ONE)
                              for t in initial), ZERO)
    return res


# ---------------------------------------------------------------------------------------------- strategies

@dataclass(frozen=True)
class BuilderConfig:
    capital: Decimal
    cash_usd: Decimal = ZERO
    ladder_terms: tuple[str, ...] = tuple(TERMS)
    single_term: str = "3m"
    custom: tuple[tuple[str, Decimal], ...] = ()
    rolling: bool = True
    min_liquidity: Decimal = ZERO
    horizon_months: int = 12
    reinvestment: str = GROSS
    effective_date: date | None = None
    cash_follows_shift: bool = True
    checkpoint_months: tuple[int, ...] = (1, 3, 6, 12)
    checkpoint_dates: tuple[date, ...] = ()


def _equal(amount: Decimal, terms: tuple[str, ...]) -> tuple[tuple[str, Decimal], ...]:
    if not terms or amount <= 0:
        return ()
    each = (amount / len(terms)).quantize(CENT, rounding=ROUND_DOWN)
    out = [(k, each) for k in terms]
    out[-1] = (terms[-1], amount - each * (len(terms) - 1))  # remainder: allocations sum exactly to amount
    return tuple(out)


def build_strategies(cfg: BuilderConfig) -> list[StrategySpec]:
    cap = D(cfg.capital)
    if cap <= 0:
        raise ValueError("capital must be positive")
    for k in (*cfg.ladder_terms, cfg.single_term, *(k for k, _ in cfg.custom)):
        if k not in TERMS:
            raise ValueError(f"unknown term {k!r}; use one of {', '.join(TERMS)}")
    if not ZERO <= cfg.cash_usd <= cap:
        raise ValueError("cash allocation must be between 0 and the capital amount")
    if any(a < 0 for _, a in cfg.custom):
        raise ValueError("custom allocations cannot be negative")
    terms = tuple(k for k in TERMS if k in cfg.ladder_terms)
    roll = "rolling" if cfg.rolling else "held to maturity, then cash"
    out = [
        StrategySpec("cash_only", "Cash savings only", "cash_only", cap, (), cfg.rolling,
                     "all capital at the bank APY"),
        StrategySpec(f"single_{cfg.single_term}", f"Single maturity: {TERMS[cfg.single_term].label} bills",
                     "single_maturity", ZERO, ((cfg.single_term, cap),), cfg.rolling, roll),
    ]
    if terms:
        out.append(StrategySpec("equal_ladder", f"Equal-weight ladder ({', '.join(TERMS[k].label for k in terms)})",
                                "equal_ladder", ZERO, _equal(cap, terms), cfg.rolling, roll))
    custom = tuple((k, a) for k, a in cfg.custom if a > 0)
    if custom:
        allocated = cfg.cash_usd + sum((a for _, a in custom), ZERO)
        if allocated > cap:
            raise ValueError(f"cash plus custom allocations (${allocated}) exceed capital (${cap})")
        note = roll + ("" if allocated == cap else f"; unallocated ${cap - allocated} held in cash")
        cash_part = cap - sum((a for _, a in custom), ZERO)
        out.append(StrategySpec("custom_ladder", "Custom ladder", "custom_ladder", cash_part,
                                tuple(sorted(custom, key=lambda x: list(TERMS).index(x[0]))), cfg.rolling, note))
    if terms:
        out.append(StrategySpec("cash_and_ladder", f"Cash ${cfg.cash_usd:,} + equal-weight ladder", "cash_and_ladder",
                                cfg.cash_usd, _equal(cap - cfg.cash_usd, terms), cfg.rolling,
                                roll + ("; with no cash allocation this equals the equal-weight ladder"
                                        if cfg.cash_usd == 0 else "")))
    return out


# ------------------------------------------------------------------------------------------- requirements

@dataclass(frozen=True)
class Requirement:
    name: str
    amount: Decimal
    date: date
    basis: str  # research_example | user_entered | bucket_hypothetical | bucket_actual
    earliest_date: date | None = None
    early_liquidation_acceptable: bool | None = None


def example_requirements(start: date) -> list[Requirement]:
    """Generic hypothetical examples for exploring requirement matching. Not commitments or balances."""
    ex = (("Liquidity reserve", "2500", 0), ("Planned purchase", "1000", 2),
          ("Opportunity reserve", "1500", 3), ("Planned trip", "1000", 5),
          ("Longer-term goal", "12000", 12))
    return [Requirement(n, Decimal(a), add_months(start, m), "research_example") for n, a, m in ex]


@dataclass(frozen=True)
class RequirementMatch:
    requirement: Requirement
    evaluated: bool
    accessible: Decimal | None = None  # cash on hand at the date
    accessible_if_rolling_stopped: Decimal | None = None
    locked: Decimal | None = None  # needs an early sale
    maturities_before: tuple[tuple[date, str, Decimal], ...] = ()
    shortfall: Decimal | None = None
    cumulative_required: Decimal | None = None
    cumulative_shortfall: Decimal | None = None
    depends_on_early_liquidation: bool = False
    insufficient_capital: bool = False
    earliest_date_shortfall: Decimal | None = None
    flags: tuple[str, ...] = ()


def match_requirements(res: StrategyResult, reqs: list[Requirement]) -> list[RequirementMatch]:
    if not res.ok:
        return []
    start, end = res.inputs.start, res.inputs.horizon_end
    out = []
    ordered = sorted(reqs, key=lambda r: r.date)
    cumulative = ZERO
    for r in ordered:
        d = max(r.date, start)
        if d > end:
            out.append(RequirementMatch(r, False, flags=(f"after the {res.inputs.horizon_months}-month research "
                                                         "horizon: not evaluated (extend the horizon)",)))
            continue
        snap = res.snapshots[d]
        available = snap.accessible_if_rolling_stopped
        shortfall = max(r.amount - available, ZERO)
        cumulative += r.amount
        flags = []
        if r.date < start:
            flags.append("date already passed: evaluated at the start date")
        depends = shortfall > 0 and available + snap.locked >= r.amount
        insufficient = available + snap.locked < r.amount
        if depends:
            flags.append("meeting it requires selling bills before maturity — " + EARLY_SALE_NOTE)
            if r.early_liquidation_acceptable is False:
                flags.append("conflicts with this bucket's 'early liquidation not acceptable' setting")
        if insufficient:
            flags.append("exceeds the modeled capital in this strategy even with early sales")
        if snap.rollable > 0 and r.amount > snap.accessible:
            flags.append("assumes rolling stops at the last maturity before the date (interest after that "
                         "maturity ignored)")
        early_short = None
        if r.earliest_date and start <= r.earliest_date < d and r.earliest_date in res.snapshots:
            e = res.snapshots[r.earliest_date]
            early_short = max(r.amount - e.accessible_if_rolling_stopped, ZERO)
        mats = tuple((e.date, e.term or "", e.amount) for e in res.events if e.kind == "maturity" and e.date <= d)
        out.append(RequirementMatch(
            r, True, snap.accessible, available, snap.locked, mats, shortfall, cumulative,
            max(cumulative - available, ZERO), depends, insufficient, early_short, tuple(flags)))
    return out


# ------------------------------------------------------------------------------------------- comparison

@dataclass
class ScenarioRow:
    shift_bps: int
    results: dict[str, StrategyResult]


@dataclass
class Comparison:
    cfg: BuilderConfig
    inputs: ModelInputs
    yields: dict[str, TermYield]
    rates: TaxRates
    specs: list[StrategySpec]
    results: dict[str, StrategyResult]
    scenarios: list[ScenarioRow]
    tax_modes: dict[str, StrategyResult]
    tax_mode_strategy: str
    requirements: list[Requirement]
    matches: dict[str, list[RequirementMatch]]
    checkpoints: list[date]
    liquidity_shortfall: dict[str, Decimal]


def compare(cfg: BuilderConfig, yields: dict[str, TermYield], cash: CashRate, profile: TaxProfile, start: date,
            requirements: list[Requirement] | None = None, shifts: tuple[int, ...] = DEFAULT_SHIFTS_BPS,
            tax_mode_strategy: str = "cash_and_ladder") -> Comparison:
    requirements = requirements or []
    specs = build_strategies(cfg)
    base = ModelInputs(start, cfg.horizon_months, cash, profile, cfg.reinvestment, 0, cfg.effective_date,
                       cfg.cash_follows_shift)
    checkpoints = sorted({add_months(start, m) for m in cfg.checkpoint_months if 0 < m <= cfg.horizon_months}
                         | {d for d in cfg.checkpoint_dates if start <= d <= base.horizon_end})
    snaps = tuple(checkpoints) + tuple(r.date for r in requirements) + tuple(
        r.earliest_date for r in requirements if r.earliest_date)

    def run(inp: ModelInputs) -> dict[str, StrategyResult]:
        return {s.strategy_id: simulate(s, yields, inp, snaps) for s in specs}

    results = run(base)
    scenarios = [ScenarioRow(b, results if b == 0 else run(replace(base, shift_bps=b))) for b in shifts]
    target = next((s for s in specs if s.strategy_id == tax_mode_strategy), specs[-1])
    tax_modes = {m: (results[target.strategy_id] if m == cfg.reinvestment else
                     simulate(target, yields, replace(base, reinvestment=m), snaps)) for m in REINVESTMENT_MODES}
    matches = {sid: match_requirements(r, requirements) for sid, r in results.items()}
    shortfall = {s.strategy_id: max(cfg.min_liquidity - s.cash_usd, ZERO) for s in specs}
    return Comparison(cfg, base, yields, tax_rates(profile), specs, results, scenarios, tax_modes,
                      target.strategy_id, requirements, matches, checkpoints, shortfall)


# ------------------------------------------------------------------------------------ settings and output

def comparison_from_settings(conn: sqlite3.Connection, settings: Settings, snapshot: MarketSnapshot,
                             start: date) -> Comparison | None:
    from fixed_income_lab.research import buckets as bk

    cm = settings.capital_maturity
    if not cm.enabled:
        return None
    cash = default_cash_rate(conn, cm.fallback_cash_apy)
    if cash is None:
        return None
    stored = bk.list_buckets(conn)
    cfg = BuilderConfig(
        capital=settings.default_capital_usd, cash_usd=cm.cash_allocation_usd, ladder_terms=cm.ladder_terms,
        single_term=cm.single_term, custom=cm.custom_allocation_usd, rolling=cm.rolling,
        min_liquidity=bk.total_min_liquidity(stored), horizon_months=cm.horizon_months,
        reinvestment=cm.reinvestment, cash_follows_shift=cm.cash_follows_scenario,
        checkpoint_months=cm.checkpoint_months)
    return compare(cfg, term_yields(snapshot), cash, settings.tax_profile, start, bk.requirements_from(stored))


def _s(v: Decimal | None, places: int = 2) -> str | None:
    return to_str(v, places) if v is not None else None


def _avail(a: Availability) -> dict:
    return {"date": a.date.isoformat(), "accessible_cash_usd": _s(a.accessible),
            "rollable_usd": _s(a.rollable), "accessible_if_rolling_stopped_usd": _s(a.accessible_if_rolling_stopped),
            "locked_until_maturity_usd": _s(a.locked), "invested_accreted_usd": _s(a.invested),
            "total_usd": _s(a.total)}


def result_dict(r: StrategyResult, checkpoints: list[date], min_liquidity: Decimal) -> dict:
    s = r.spec
    out = {
        "strategy_id": s.strategy_id, "label": s.label, "kind": s.kind, "rolling": s.rolling, "note": s.note,
        "hypothetical": True, "executable": False, "acquisition_eligible": False,
        "modeled": r.ok, "unavailable_reason": r.unavailable, "warnings": list(r.warnings),
        "allocation": {"capital_usd": _s(s.capital), "cash_usd": _s(s.cash_usd),
                       "treasury_bills": [{"term": k, "bill": TERMS[k].bill, "amount_usd": _s(a)}
                                          for k, a in s.allocations]},
        "liquidity": {"immediately_accessible_usd": _s(s.cash_usd), "minimum_required_usd": _s(min_liquidity),
                      "shortfall_usd": _s(max(min_liquidity - s.cash_usd, ZERO))},
    }
    if not r.ok:
        return out
    out.update({
        "initial_purchases": [{
            "term": t.term.key, "bill": t.term.bill, "purchase_date": t.purchase_date.isoformat(),
            "modeled_maturity_date": t.maturity_date.isoformat(), "benchmark_yield_pct": _s(t.yield_pct, 4),
            "yield_series": t.yield_series, "yield_source": t.yield_source,
            "yield_observation_date": t.yield_observation_date.isoformat() if t.yield_observation_date else None,
            "modeled_price_per_100": _s(t.price_per_100, 6), "purchase_cost_usd": _s(t.cost),
            "modeled_maturity_proceeds_usd": _s(t.face), "modeled_interest_usd": _s(t.interest),
        } for t in r.tranches if t.initial],
        "maturity_cash_flows": [{"date": e.date.isoformat(), "kind": e.kind, "term": e.term,
                                 "amount_usd": _s(e.amount), "detail": e.detail}
                                for e in r.events if e.kind != "purchase"],
        "income": {
            "gross_usd": _s(r.gross_income), "treasury_interest_usd": _s(r.treasury_interest),
            "treasury_interest_accrued_on_open_bills_usd": _s(r.treasury_interest_accrued),
            "cash_interest_usd": _s(r.cash_interest), "estimated_tax_usd": _s(r.tax),
            "after_tax_usd": _s(r.after_tax_income), "gross_annualized_pct": _s(r.gross_annualized, 4),
            "after_tax_annualized_pct": _s(r.after_tax_annualized, 4)},
        "weighted_average_maturity_days": {"invested": _s(r.wam_days_invested, 1),
                                           "including_cash": _s(r.wam_days_total, 1)},
        "reinvestment_exposure": {"reinvestments": r.reinvested_count,
                                  "reinvested_usd": _s(r.reinvested_amount),
                                  "income_at_rates_fixed_at_start_usd": _s(r.locked_interest),
                                  "variable_rate_income_share_pct": _s(r.variable_rate_income_share, 1)},
        "market_value_risk": {"mark_to_market_change_plus_100bp_usd": _s(r.mtm_plus_100bp),
                              "note": "Immediate +100 bp change in the initial bills' modeled value if sold; "
                                      "not realized if held to maturity (absent default)."},
        "capital_availability": [_avail(r.snapshots[d]) for d in [r.inputs.start, *checkpoints]
                                 if d in r.snapshots],
        "at_horizon": _avail(r.horizon),
    })
    return out


def match_dict(m: RequirementMatch) -> dict:
    r = m.requirement
    return {"name": r.name, "amount_usd": _s(r.amount), "date": r.date.isoformat(), "basis": r.basis,
            "evaluated": m.evaluated, "accessible_cash_usd": _s(m.accessible),
            "accessible_if_rolling_stopped_usd": _s(m.accessible_if_rolling_stopped),
            "remaining_invested_locked_usd": _s(m.locked),
            "scheduled_maturities_before": [{"date": d.isoformat(), "term": t, "amount_usd": _s(a)}
                                            for d, t, a in m.maturities_before],
            "shortfall_usd": _s(m.shortfall), "cumulative_required_usd": _s(m.cumulative_required),
            "cumulative_shortfall_usd": _s(m.cumulative_shortfall),
            "depends_on_early_liquidation": m.depends_on_early_liquidation,
            "insufficient_capital": m.insufficient_capital, "flags": list(m.flags)}


def assumptions(c: Comparison) -> list[str]:
    i, cash = c.inputs, c.inputs.cash
    p = i.profile
    return [
        f"Capital ${c.cfg.capital:,} is hypothetical, independent of recorded balances; nothing is reserved for "
        "any bucket automatically.",
        f"Start {i.start}; horizon {i.horizon_months} months (to {i.horizon_end}).",
        f"Cash APY {cash.apy}% from {cash.label} [{cash.verification}]"
        + (f", observed {cash.observation_date}" if cash.observation_date else "") + "; compounded daily, "
        "credited monthly, held fixed unless a scenario moves it.",
        "Bill yields: latest Treasury par yield benchmarks (bond-equivalent basis) used as modeled investment "
        "rates; not executable quotes.",
        f"Tax profile '{p.label}' [{p.status}]: Treasury interest {to_str(c.rates.treasury, 3)}% "
        f"({c.rates.treasury_formula}); cash interest {to_str(c.rates.cash, 3)}% ({c.rates.cash_formula}).",
        f"Reinvestment convention: {REINVESTMENT_MODES[i.reinvestment]}; "
        f"{'rolling into the same term' if c.cfg.rolling else 'non-rolling (proceeds to cash)'}.",
        f"Scenarios shift Treasury yields for purchases on or after {i.effective}, excluding the initial "
        "allocation; " + ("the cash APY moves by the same amount (assumption)." if i.cash_follows_shift
                          else "the cash APY is held fixed."),
        f"Minimum immediate liquidity ${c.cfg.min_liquidity:,} (sum of configured buckets).",
    ]


def comparison_dict(c: Comparison) -> dict:
    yields = [{"term": k, "bill": ty.term.bill, "benchmark_id": ty.term.benchmark_id,
               "value_pct": _s(ty.value, 4) if ty.value is not None else None, "convention": cv.CMT_PAR,
               "series_id": ty.series_id, "source": ty.source,
               "observation_date": ty.observation_date.isoformat() if ty.observation_date else None,
               "data_quality": ty.freshness} for k, ty in c.yields.items()]
    return {
        "hypothetical": True,
        "start_date": c.inputs.start.isoformat(),
        "horizon_end": c.inputs.horizon_end.isoformat(),
        "capital_usd": _s(c.cfg.capital),
        "capital_basis": "hypothetical",
        "cash_rate": {"apy_pct": to_str(c.inputs.cash.apy), "label": c.inputs.cash.label,
                      "verification_status": c.inputs.cash.verification,
                      "observation_date": (c.inputs.cash.observation_date.isoformat()
                                           if c.inputs.cash.observation_date else None)},
        "tax": {"profile_status": c.inputs.profile.status, "profile_label": c.inputs.profile.label,
                "treasury_interest_rate_pct": _s(c.rates.treasury, 3),
                "cash_interest_rate_pct": _s(c.rates.cash, 3)},
        "reinvestment": {"mode": c.inputs.reinvestment, "rolling": c.cfg.rolling,
                         "scenario_effective_date": c.inputs.effective.isoformat(),
                         "cash_follows_scenario": c.inputs.cash_follows_shift},
        "benchmark_inputs": yields,
        "assumptions": assumptions(c),
        "strategies": [result_dict(c.results[s.strategy_id], c.checkpoints, c.cfg.min_liquidity) for s in c.specs],
        "scenarios": [{"shift_bps": row.shift_bps, "results": [{
            "strategy_id": sid, "after_tax_income_usd": _s(r.after_tax_income) if r.ok else None,
            "gross_income_usd": _s(r.gross_income) if r.ok else None,
            "accessible_if_rolling_stopped_at_horizon_usd": _s(r.horizon.accessible_if_rolling_stopped) if r.ok
            else None,
            "availability": [_avail(r.snapshots[d]) for d in c.checkpoints if r.ok and d in r.snapshots],
        } for sid, r in row.results.items()]} for row in c.scenarios],
        "tax_conventions": {"strategy_id": c.tax_mode_strategy, "results": [{
            "mode": m, "description": REINVESTMENT_MODES[m],
            "gross_income_usd": _s(r.gross_income) if r.ok else None,
            "estimated_tax_usd": _s(r.tax) if r.ok else None,
            "after_tax_income_usd": _s(r.after_tax_income) if r.ok else None} for m, r in c.tax_modes.items()]},
        "requirements": [{"strategy_id": sid, "matches": [match_dict(m) for m in ms]}
                         for sid, ms in c.matches.items()],
        "limitations": list(LIMITATIONS),
        "note": HYPOTHETICAL_NOTE,
    }
