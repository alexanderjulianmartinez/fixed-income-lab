"""Fund-specific tax assumptions for after-tax income estimates (extends research/taxes.py).

Distribution types are kept apart: direct Treasury interest (state/local exempt by statute) is NOT the same as a
Treasury fund's distributions. A fund passes the exemption through only for the share of its income that came from
US government obligations, as disclosed annually by the fund, and some states (e.g. CA, CT, NY) allow it only when
the fund meets asset thresholds. Municipal funds are federally exempt only for their exempt-interest dividends, and
state-exempt only for bonds of your state. Capital gain distributions are taxed at capital-gain rates, which the
tax profile does not contain: they are excluded, and standardized SEC yields measure income only.

Status of an estimate:
* ``estimated`` - every input is a verified disclosure, an explicit user assumption or a general rule;
* ``range``     - a required disclosure is missing: no definitive figure, only bounds (most and least taxed);
* ``not_modeled`` - equity reference funds.

Rates use the existing marginal-rate model: fed×f_fed + state×f_state + local×f_local + NIIT×f_niit.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from fixed_income_lab.config import TaxProfile
from fixed_income_lab.research import taxes as tx
from fixed_income_lab.research.funds import FundConfig

ONE, ZERO, HUNDRED = Decimal(1), Decimal(0), Decimal(100)
CAPITAL_GAINS_NOTE = ("Capital gain distributions (taxed at capital-gain rates, not in the tax profile) are "
                      "excluded; standardized SEC yields measure income only.")


@dataclass(frozen=True)
class FundTax:
    status: str  # estimated | range | not_modeled
    rate: Decimal | None  # effective marginal rate on the fund's income distributions, percent
    low_rate: Decimal | None  # range: least-taxed bound
    high_rate: Decimal | None  # range: most-taxed bound
    formula: str
    basis: str
    notes: tuple[str, ...]

    @property
    def definitive(self) -> bool:
        return self.status == "estimated"


def _fr(fed: Decimal, state: Decimal, local: Decimal, profile: TaxProfile) -> tx.Fractions:
    return tx.Fractions(federal=fed, state=state, local=local, niit=fed if profile.niit_applies else ZERO,
                        unknown_levels=())


def _rate(fed: Decimal, state: Decimal, local: Decimal, profile: TaxProfile) -> tuple[Decimal, str]:
    f = _fr(fed, state, local, profile)
    return tx.effective_tax_rate(profile, f), tx.rate_formula(profile, f)


def _src(fund: FundConfig) -> str:
    t = fund.tax
    year = f" ({t.tax_year} tax year)" if t.tax_year else ""
    return f"{t.verification}{year}: {t.source}"


def fund_tax(fund: FundConfig, profile: TaxProfile) -> FundTax:
    t = fund.tax
    profile_note = (f"Tax profile {profile.status}: rates are illustrative." if not profile.is_confirmed
                    else "Tax profile user_confirmed.")
    if fund.tax_character == "equity":
        return FundTax("not_modeled", None, None, None, "", "", ("Equity reference: dividends not modeled.",))
    if fund.tax_character in ("treasury_fund", "government_mmf", "prime_mmf", "taxable_bond"):
        if t.us_gov_obligations_pct is not None:
            taxable = ONE - t.us_gov_obligations_pct / HUNDRED
            rate, formula = _rate(ONE, taxable, taxable, profile)
            return FundTax("estimated", rate, None, None, formula, _src(fund), (
                f"{t.us_gov_obligations_pct}% of income from US government obligations treated as state/local "
                f"exempt ({_src(fund)}). Prior-year disclosure applied to current yields.", t.notes, profile_note,
                CAPITAL_GAINS_NOTE))
        high, high_f = _rate(ONE, ONE, ONE, profile)
        if fund.tax_character in ("treasury_fund", "government_mmf"):
            low, _ = _rate(ONE, ZERO, ZERO, profile)
            return FundTax("range", None, low, high, high_f, "no verified US-obligation share", (
                "No verified annual disclosure of the US-government-obligation share is configured, so no "
                "definitive after-tax figure is given. Bounds: fully state/local exempt (least taxed) to fully "
                "taxable (most taxed). Do not assume a Treasury fund is fully exempt; state thresholds may apply.",
                profile_note, CAPITAL_GAINS_NOTE))
        return FundTax("estimated", high, None, None, high_f, "simplified_estimate: treated as fully taxable", (
            "Corporate/aggregate/prime interest treated as fully taxable at every level. A disclosed "
            "US-obligation share could lower state/local tax where state thresholds are met.", profile_note,
            CAPITAL_GAINS_NOTE))
    # municipal
    if t.federal_exempt_pct is not None and t.state_exempt_pct is not None:
        fed = ONE - t.federal_exempt_pct / HUNDRED
        st = ONE - t.state_exempt_pct / HUNDRED
        rate, formula = _rate(fed, st, st, profile)
        return FundTax("estimated", rate, None, None, formula, _src(fund), (
            f"{t.federal_exempt_pct}% federally exempt-interest dividends, {t.state_exempt_pct}% exempt for the "
            f"profile's state ({_src(fund)}). AMT exposure is not modeled.", t.notes, profile_note,
            CAPITAL_GAINS_NOTE))
    high, high_f = _rate(ONE, ONE, ONE, profile)
    return FundTax("range", None, ZERO, high, high_f, "no verified exempt-interest shares", (
        "No verified federal exempt-interest share or in-state share is configured: a municipal fund is not "
        "assumed fully exempt. Bounds: fully exempt to fully taxable. Any issuer 'tax-equivalent yield' uses the "
        "issuer's own assumed tax rate, not your profile.", profile_note, CAPITAL_GAINS_NOTE))


def after_tax(yield_pct: Decimal | None, ft: FundTax) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """(estimate, low bound, high bound) of the after-tax yield. The estimate is None unless definitive."""
    if yield_pct is None or ft.status == "not_modeled":
        return None, None, None
    if ft.rate is not None:
        v = tx.after_tax_yield(yield_pct, ft.rate)
        return v, v, v
    # least-taxed bound gives the highest after-tax yield
    return None, tx.after_tax_yield(yield_pct, ft.high_rate), tx.after_tax_yield(yield_pct, ft.low_rate)
