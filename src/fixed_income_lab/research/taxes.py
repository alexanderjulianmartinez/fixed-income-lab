"""Simplified marginal-rate after-tax yield model.

    effective_tax_rate = federal_rate x federal_taxable_fraction
                       + state_rate   x state_taxable_fraction
                       + local_rate   x local_taxable_fraction
                       + niit_rate    x niit_taxable_fraction
    after_tax_yield    = normalized_yield x (1 - effective_tax_rate)

This is a comparison model at the margin, not a tax liability calculator. It ignores state tax
deductibility against federal tax (SALT cap), AMT, phase-outs, the NIIT threshold mechanics and
fund-specific qualification rules. It is not personalized tax advice.

All rates are in percent.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from fixed_income_lab.config import TaxProfile
from fixed_income_lab.decimals import BPS_PER_PERCENT, D, money

TAXABLE = "taxable"
EXEMPT = "exempt"
PARTIAL = "partial"
UNKNOWN = "unknown"
TREATMENTS = (TAXABLE, EXEMPT, PARTIAL, UNKNOWN)

# How we know the treatment.
VERIFIED = "verified"  # statutory/general rule that applies to the instrument as described
USER_ASSUMPTION = "user_assumption"  # entered by the user (e.g. a fund's US-obligation percentage)
SIMPLIFIED = "simplified_estimate"
BASIS_UNKNOWN = "unknown"
BASES = (VERIFIED, USER_ASSUMPTION, SIMPLIFIED, BASIS_UNKNOWN)

ONE = Decimal(1)
ZERO = Decimal(0)
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class TaxTreatment:
    federal: str
    state: str
    local: str
    state_taxable_fraction: Decimal | None = None
    local_taxable_fraction: Decimal | None = None
    basis: str = BASIS_UNKNOWN
    note: str = ""

    def __post_init__(self) -> None:
        for level in (self.federal, self.state, self.local):
            if level not in TREATMENTS:
                raise ValueError(f"unknown tax treatment {level!r}")
        if self.federal == PARTIAL:
            raise ValueError("partial federal treatment is not supported in v0.1")
        for level, frac in ((self.state, self.state_taxable_fraction), (self.local, self.local_taxable_fraction)):
            if level == PARTIAL and (frac is None or not ZERO <= frac <= ONE):
                raise ValueError("partial treatment needs a taxable fraction between 0 and 1")
        if self.basis not in BASES:
            raise ValueError(f"unknown tax basis {self.basis!r}")


DIRECT_TREASURY = TaxTreatment(
    TAXABLE, EXEMPT, EXEMPT, basis=VERIFIED,
    note="Interest on direct US Treasury obligations is federally taxable and exempt from state and local "
         "income tax (31 U.S.C. 3124).")

BANK_DEPOSIT = TaxTreatment(
    TAXABLE, TAXABLE, TAXABLE, basis=VERIFIED,
    note="Bank deposit interest is taxable at federal, state and local levels.")


@dataclass(frozen=True)
class Fractions:
    federal: Decimal
    state: Decimal
    local: Decimal
    niit: Decimal
    unknown_levels: tuple[str, ...]  # levels whose treatment is unknown (assumed fully taxable)


def _fraction(treatment: str, partial: Decimal | None) -> Decimal:
    if treatment == EXEMPT:
        return ZERO
    if treatment == PARTIAL:
        assert partial is not None
        return partial
    return ONE  # taxable, or unknown -> conservatively fully taxable (flagged)


def fractions_for(t: TaxTreatment, profile: TaxProfile) -> Fractions:
    fed = _fraction(t.federal, None)
    unknown = tuple(name for name, level in (("federal", t.federal), ("state", t.state), ("local", t.local))
                    if level == UNKNOWN)
    return Fractions(
        federal=fed,
        state=_fraction(t.state, t.state_taxable_fraction),
        local=_fraction(t.local, t.local_taxable_fraction),
        niit=fed if profile.niit_applies else ZERO,  # taxable interest is net investment income
        unknown_levels=unknown,
    )


def effective_tax_rate(profile: TaxProfile, f: Fractions) -> Decimal:
    return (profile.federal_ordinary_rate * f.federal + profile.state_rate * f.state
            + profile.local_rate * f.local + profile.niit_rate * f.niit)


def after_tax_yield(normalized_yield: Decimal, effective_rate: Decimal) -> Decimal:
    return D(normalized_yield) * (ONE - D(effective_rate) / HUNDRED)


def annual_income(capital_usd: Decimal, yield_pct: Decimal) -> Decimal:
    return money(D(capital_usd) * D(yield_pct) / HUNDRED)


def yield_needed(target_after_tax: Decimal, effective_rate: Decimal) -> Decimal | None:
    """Pre-tax yield that delivers `target_after_tax` at `effective_rate`.

    With the fully-taxable rate this is the tax-equivalent yield; with a specific product's rate it is
    that product's break-even yield versus the target.
    """
    remaining = ONE - D(effective_rate) / HUNDRED
    if remaining <= ZERO:
        return None
    return D(target_after_tax) / remaining


def fully_taxable_rate(profile: TaxProfile) -> Decimal:
    return effective_tax_rate(profile, fractions_for(BANK_DEPOSIT, profile))


@dataclass(frozen=True)
class PairComparison:
    a_after_tax: Decimal
    b_after_tax: Decimal
    a_income: Decimal
    b_income: Decimal
    income_difference: Decimal  # b - a, USD
    advantage_bps: Decimal  # (b - a) after-tax, basis points


def compare_pair(a_yield: Decimal, a_rate: Decimal, b_yield: Decimal, b_rate: Decimal,
                 capital: Decimal) -> PairComparison:
    a_at, b_at = after_tax_yield(a_yield, a_rate), after_tax_yield(b_yield, b_rate)
    a_inc, b_inc = annual_income(capital, a_at), annual_income(capital, b_at)
    return PairComparison(a_at, b_at, a_inc, b_inc, b_inc - a_inc, (b_at - a_at) * BPS_PER_PERCENT)


def rate_formula(profile: TaxProfile, f: Fractions) -> str:
    """Effective-rate calculation with the actual rates and taxable fractions, for display."""
    def frac(x: Decimal) -> str:
        return format(x.normalize(), "f")

    parts = [f"fed {profile.federal_ordinary_rate}%×{frac(f.federal)}", f"state {profile.state_rate}%×{frac(f.state)}",
             f"local {profile.local_rate}%×{frac(f.local)}", f"NIIT {profile.niit_rate}%×{frac(f.niit)}"]
    return " + ".join(parts) + f" = {effective_tax_rate(profile, f).quantize(Decimal('0.001'))}%"
