"""Valuation of conventional fixed-rate bullet bonds: price, yield, accrued interest, duration, DV01, convexity.

This is a research and teaching tool, not an institutional-grade pricing library. It supports only
conventional, noncallable, fixed-rate bullet bonds with regular coupons. Callables, floating-rate notes, credit
or default modelling, day-count calendars, holiday calendars, settlement dates, ex-dividend periods and odd
first/last coupons are not supported.

Conventions
-----------
* Inputs: ``face`` in USD (Decimal > 0); ``coupon_rate`` annual, in PERCENT (Decimal >= 0); ``maturity_years``
  (Decimal, 0 < m <= 100); ``frequency`` coupons per year, one of 1, 2, 4, 12. Floats are refused (``decimals.D``).
* Yields are annual, in PERCENT, compounded at the coupon frequency (the bond-equivalent convention when
  ``frequency == 2``). The per-period discount base is ``1 + y / (100 f)`` and must be > 0.
* Remaining maturity need not be a whole number of periods. With ``x = maturity_years * f`` (exact),
  ``n = ceil(x)`` coupons remain and ``w = x - (n - 1)`` in (0, 1] is the fraction of the current coupon period
  still to run. Cash flow ``k = 1..n`` occurs at ``p_k = w + k - 1`` periods (``p_k / f`` years) and pays
  ``face * coupon_rate / 100 / f``; the last one also repays face. This is the "street" convention, measured in
  period fractions instead of day counts.
* Dirty (full) price ``= sum CF_k / (1 + y/(100 f)) ** p_k``. Accrued interest ``= coupon_per_period * (1 - w)``
  (linear in the period fraction). Clean price ``= dirty - accrued``. On a coupon date (integer ``x``) ``w = 1``
  and accrued is zero.
* Current yield ``= annual coupon / clean price`` (percent).
* Yield from a clean price: safeguarded Newton-Raphson with bisection fallback, bracket
  ``y / (100 f)`` in ``[-0.99, ...]`` up to ``y = 100%``; converged when ``|price error| < 1e-12 * face``,
  at most 200 iterations; ``ValueError`` if no yield in the bracket reproduces the price.
* Macaulay duration (years) ``= sum (p_k / f) PV_k / dirty``; modified ``= Macaulay / (1 + y/(100 f))``.
* DV01 (USD per 1 bp for the given face) by full repricing, central difference:
  ``(dirty(y - 1bp) - dirty(y + 1bp)) / 2``. ``dv01_duration = modified * dirty * 0.0001`` is the analytic
  first-order approximation, kept for teaching.
* Convexity (years^2) ``= sum PV_k p_k (p_k + 1) / (dirty f^2 (1 + y/(100 f))^2)``.
* Decimal end to end at 34 significant digits. Results are not quantized; callers format for display.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from fixed_income_lab.decimals import D

SUPPORTED_FREQUENCIES = (1, 2, 4, 12)
MAX_MATURITY_YEARS = Decimal(100)
DEFAULT_SHIFTS_BPS = (-200, -100, -50, 0, 50, 100, 200)

ONE = Decimal(1)
HUNDRED = Decimal(100)
ONE_BP = Decimal("0.01")  # in percent
BP_FRACTION = Decimal("0.0001")  # 1 bp as a decimal fraction
HALF = Decimal("0.5")

YIELD_FLOOR_PER_PERIOD = Decimal("-0.99")  # solver lower bound on y / (100 f)
YIELD_CAP_PERCENT = Decimal(100)  # solver upper bound on y (annual percent)
PRICE_TOLERANCE = Decimal("1e-12")  # times face
MAX_ITERATIONS = 200
PAR_TOLERANCE = Decimal("1e-9")  # times face

INVALID_YIELD_NOTE = "invalid: yield below -100% per period"


def _decimal_input(name: str, value: object) -> Decimal:
    result = D(value)  # TypeError for floats and bools, by design
    if not result.is_finite():
        raise ValueError(f"{name} must be a finite number, got {result}")
    return result


@dataclass(frozen=True)
class Bond:
    face: Decimal
    coupon_rate: Decimal
    maturity_years: Decimal
    frequency: int

    def __post_init__(self) -> None:
        face = _decimal_input("face", self.face)
        coupon = _decimal_input("coupon_rate", self.coupon_rate)
        maturity = _decimal_input("maturity_years", self.maturity_years)
        if face <= 0:
            raise ValueError(f"face must be > 0, got {face}")
        if coupon < 0:
            raise ValueError(f"coupon_rate (annual percent) must be >= 0, got {coupon}")
        if maturity <= 0:
            raise ValueError(f"maturity_years must be > 0, got {maturity}")
        if maturity > MAX_MATURITY_YEARS:
            raise ValueError(f"maturity_years must be <= {MAX_MATURITY_YEARS}, got {maturity}")
        if isinstance(self.frequency, bool) or not isinstance(self.frequency, int):
            raise ValueError(f"frequency must be an int in {SUPPORTED_FREQUENCIES}, got {self.frequency!r}")
        if self.frequency not in SUPPORTED_FREQUENCIES:
            raise ValueError(f"frequency must be one of {SUPPORTED_FREQUENCIES}, got {self.frequency}")
        object.__setattr__(self, "face", face)
        object.__setattr__(self, "coupon_rate", coupon)
        object.__setattr__(self, "maturity_years", maturity)

    @property
    def coupon_per_period(self) -> Decimal:
        return self.face * self.coupon_rate / HUNDRED / Decimal(self.frequency)

    @property
    def annual_coupon(self) -> Decimal:
        return self.face * self.coupon_rate / HUNDRED

    @property
    def periods(self) -> Decimal:
        """x = maturity_years * frequency, exact."""
        return self.maturity_years * Decimal(self.frequency)

    @property
    def payment_count(self) -> int:
        """n = ceil(x)."""
        return int(self.periods.to_integral_value(rounding=ROUND_CEILING))

    @property
    def first_period_fraction(self) -> Decimal:
        """w = x - (n - 1), in (0, 1]."""
        return self.periods - Decimal(self.payment_count - 1)


@dataclass(frozen=True)
class CashFlow:
    number: int
    period: Decimal
    time_years: Decimal
    coupon: Decimal
    principal: Decimal
    discount_factor: Decimal
    present_value: Decimal

    @property
    def total(self) -> Decimal:
        return self.coupon + self.principal


@dataclass(frozen=True)
class Valuation:
    bond: Bond
    ytm: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    clean_price: Decimal
    clean_price_per_100: Decimal
    current_yield: Decimal | None
    macaulay_duration: Decimal
    modified_duration: Decimal
    dv01: Decimal
    dv01_duration: Decimal
    convexity: Decimal
    cash_flows: list[CashFlow]
    total_coupons: Decimal
    total_principal: Decimal
    premium_discount: str


@dataclass(frozen=True)
class Scenario:
    shift_bps: int
    ytm: Decimal | None
    clean_price: Decimal | None
    price_change: Decimal | None
    pct_change: Decimal | None
    duration_estimate: Decimal | None
    duration_convexity_estimate: Decimal | None
    note: str


# --- internals ---------------------------------------------------------------------------------------------


def _base(bond: Bond, ytm: Decimal) -> Decimal:
    """Per-period growth factor 1 + y/(100 f); ValueError unless > 0."""
    y = _decimal_input("ytm", ytm)
    base = ONE + y / (HUNDRED * Decimal(bond.frequency))
    if base <= 0:
        raise ValueError(f"{INVALID_YIELD_NOTE} (ytm {y}% at frequency {bond.frequency})")
    return base


def _schedule(bond: Bond) -> list[tuple[int, Decimal, Decimal, Decimal]]:
    """(k, p_k, coupon, principal) for every remaining payment."""
    n = bond.payment_count
    w = bond.first_period_fraction
    cpn = bond.coupon_per_period
    return [(k, w + Decimal(k - 1), cpn, bond.face if k == n else Decimal(0)) for k in range(1, n + 1)]


def _discount_factors(bond: Bond, base: Decimal) -> list[Decimal]:
    """base ** -p_k, computed as base ** -w times successive powers of 1/base (exact for integer exponents)."""
    n = bond.payment_count
    v = ONE / base
    first = base ** (-bond.first_period_fraction)
    factors = [first]
    for _ in range(1, n):
        factors.append(factors[-1] * v)
    return factors


def _dirty_and_derivative(bond: Bond, ytm: Decimal) -> tuple[Decimal, Decimal]:
    """Dirty price and d(dirty)/d(ytm in percent)."""
    base = _base(bond, ytm)
    price = Decimal(0)
    weighted = Decimal(0)
    for (_, p, cpn, principal), df in zip(_schedule(bond), _discount_factors(bond, base), strict=True):
        pv = (cpn + principal) * df
        price += pv
        weighted += p * pv
    derivative = -weighted / base / (HUNDRED * Decimal(bond.frequency))
    return price, derivative


# --- public API --------------------------------------------------------------------------------------------


def cash_flows(bond: Bond, ytm: Decimal) -> list[CashFlow]:
    base = _base(bond, ytm)
    f = Decimal(bond.frequency)
    return [
        CashFlow(
            number=k,
            period=p,
            time_years=p / f,
            coupon=cpn,
            principal=principal,
            discount_factor=df,
            present_value=(cpn + principal) * df,
        )
        for (k, p, cpn, principal), df in zip(_schedule(bond), _discount_factors(bond, base), strict=True)
    ]


def dirty_price(bond: Bond, ytm: Decimal) -> Decimal:
    return sum((cf.present_value for cf in cash_flows(bond, ytm)), Decimal(0))


def accrued_interest(bond: Bond) -> Decimal:
    return bond.coupon_per_period * (ONE - bond.first_period_fraction)


def clean_price(bond: Bond, ytm: Decimal) -> Decimal:
    return dirty_price(bond, ytm) - accrued_interest(bond)


def yield_from_clean_price(bond: Bond, clean: Decimal) -> Decimal:
    """Yield to maturity (annual percent, compounded at the coupon frequency) that reproduces a clean price."""
    clean = _decimal_input("clean price", clean)
    target = clean + accrued_interest(bond)
    if target <= 0:
        raise ValueError(f"no yield solves clean price {clean}: dirty price would be <= 0")
    f = Decimal(bond.frequency)
    tolerance = PRICE_TOLERANCE * bond.face

    lo = YIELD_FLOOR_PER_PERIOD * HUNDRED * f
    hi = YIELD_CAP_PERCENT
    p_lo, _ = _dirty_and_derivative(bond, lo)
    p_hi, _ = _dirty_and_derivative(bond, hi)
    if abs(p_lo - target) < tolerance:
        return lo
    if abs(p_hi - target) < tolerance:
        return hi
    # Price falls as yield rises, so a solution needs p_hi < target < p_lo.
    if not (p_hi < target < p_lo):
        raise ValueError(
            f"no yield in [{lo}%, {hi}%] solves clean price {clean} "
            f"(achievable clean range {p_hi - accrued_interest(bond)} to {p_lo - accrued_interest(bond)})"
        )

    # Starting guess: the textbook approximate yield, clamped into the bracket.
    years = bond.maturity_years
    guess = (bond.annual_coupon + (bond.face - clean) / years) / ((bond.face + clean) / 2) * HUNDRED
    y = guess if lo < guess < hi else (lo + hi) / 2

    for _ in range(MAX_ITERATIONS):
        price, slope = _dirty_and_derivative(bond, y)
        error = price - target
        if abs(error) < tolerance:
            return y
        if error > 0:
            lo = y  # price too high: yield must rise
        else:
            hi = y
        candidate = y - error / slope if slope != 0 else None
        y = candidate if candidate is not None and lo < candidate < hi else (lo + hi) / 2
    raise ValueError(f"yield solver did not converge for clean price {clean} within {MAX_ITERATIONS} iterations")


def value(bond: Bond, *, ytm: Decimal | None = None, clean_price: Decimal | None = None) -> Valuation:
    """Full valuation from exactly one of a yield (percent) or a clean price (USD for the given face)."""
    if (ytm is None) == (clean_price is None):
        raise ValueError("value() needs exactly one of ytm or clean_price")
    if ytm is not None:
        y = _decimal_input("ytm", ytm)
    else:
        assert clean_price is not None
        y = yield_from_clean_price(bond, clean_price)
    base = _base(bond, y)
    f = Decimal(bond.frequency)

    flows = cash_flows(bond, y)
    dirty = sum((cf.present_value for cf in flows), Decimal(0))
    accrued = accrued_interest(bond)
    clean = dirty - accrued

    macaulay = sum((cf.time_years * cf.present_value for cf in flows), Decimal(0)) / dirty
    modified = macaulay / base
    convexity = sum((cf.present_value * cf.period * (cf.period + ONE) for cf in flows), Decimal(0)) / (
        dirty * f * f * base * base
    )
    dv01 = (dirty_price(bond, y - ONE_BP) - dirty_price(bond, y + ONE_BP)) / 2

    tolerance = PAR_TOLERANCE * bond.face
    if clean - bond.face > tolerance:
        premium_discount = "premium"
    elif bond.face - clean > tolerance:
        premium_discount = "discount"
    else:
        premium_discount = "par"

    return Valuation(
        bond=bond,
        ytm=y,
        dirty_price=dirty,
        accrued_interest=accrued,
        clean_price=clean,
        clean_price_per_100=clean / bond.face * HUNDRED,
        current_yield=bond.annual_coupon / clean * HUNDRED if clean > 0 else None,
        macaulay_duration=macaulay,
        modified_duration=modified,
        dv01=dv01,
        dv01_duration=modified * dirty * BP_FRACTION,
        convexity=convexity,
        cash_flows=flows,
        total_coupons=bond.coupon_per_period * Decimal(bond.payment_count),
        total_principal=bond.face,
        premium_discount=premium_discount,
    )


def scenarios(valuation: Valuation, shifts_bps=DEFAULT_SHIFTS_BPS) -> list[Scenario]:
    """Parallel yield shifts with full repricing, next to duration and duration+convexity estimates.

    Price changes are in USD of clean price (equal to the dirty change: accrued does not depend on yield).
    """
    bond = valuation.bond
    results = []
    for shift in shifts_bps:
        if isinstance(shift, bool) or not isinstance(shift, int):
            raise ValueError(f"shift_bps must be an int, got {shift!r}")
        y = valuation.ytm + Decimal(shift) * ONE_BP
        dy = Decimal(shift) * BP_FRACTION
        try:
            _base(bond, y)
        except ValueError:
            results.append(Scenario(shift, y, None, None, None, None, None, INVALID_YIELD_NOTE))
            continue
        price = valuation.clean_price if shift == 0 else clean_price(bond, y)
        change = price - valuation.clean_price
        pct = change / valuation.clean_price * HUNDRED if valuation.clean_price != 0 else None
        duration_est = -valuation.modified_duration * dy * valuation.dirty_price
        convexity_est = duration_est + HALF * valuation.convexity * dy * dy * valuation.dirty_price
        note = "base case" if shift == 0 else "full repricing"
        results.append(Scenario(shift, y, price, change, pct, duration_est, convexity_est, note))
    return results


def duration_only_clean_price(valuation: Valuation, ytm: Decimal) -> Decimal:
    """First-order (modified duration) approximation of the clean price at `ytm` (percent), for charts:
    clean − D_mod × Δy × dirty, the same estimate the scenario table shows in dollars."""
    return valuation.clean_price - valuation.modified_duration * (D(ytm) - valuation.ytm) / HUNDRED \
        * valuation.dirty_price
