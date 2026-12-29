"""Yield conventions and conversion to an estimated comparable annual yield.

Different quotes are NOT interchangeable. Every quote keeps its original convention; conversion to
an effective-annual basis happens only when the inputs needed for it exist, and every converted
value says whether it is exact or an annualized estimate.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from fixed_income_lab.decimals import D

BANK_APY = "bank_apy"
SEC_7DAY = "sec_7day_yield"
SEC_7DAY_EFFECTIVE = "sec_7day_effective_yield"
CMT_PAR = "constant_maturity_par_yield"
REAL_CMT_PAR = "constant_maturity_real_par_yield"
TBILL_DISCOUNT = "treasury_bill_discount_yield"
EFFECTIVE_ANNUAL = "effective_annual_yield"
REALIZED_HPR = "realized_holding_period_return"
# v0.4 fund conventions.
SEC_30DAY = "sec_30day_yield"
TTM_DISTRIBUTION = "ttm_distribution_yield"
DISTRIBUTION_YIELD = "distribution_yield"
PORTFOLIO_YTM = "portfolio_yield_to_maturity"

CONVENTIONS: dict[str, str] = {
    BANK_APY: "Bank APY (effective annual yield including compounding; variable rate)",
    SEC_7DAY: "Money market 7-day SEC yield (net of expenses, simple annualization of one week)",
    SEC_7DAY_EFFECTIVE: "Money market 7-day effective yield (one week's income, compounded annually)",
    CMT_PAR: "Treasury constant-maturity par yield (bond-equivalent basis benchmark)",
    REAL_CMT_PAR: "Treasury real constant-maturity par yield (TIPS-based benchmark)",
    TBILL_DISCOUNT: "Treasury bill bank discount yield (face-value, 360-day basis)",
    EFFECTIVE_ANNUAL: "Effective annual yield",
    REALIZED_HPR: "Realized holding-period return (backward-looking)",
    SEC_30DAY: "30-day SEC yield (standardized; net investment income of the last 30 days after expenses, "
               "annualized with semiannual compounding)",
    TTM_DISTRIBUTION: "Trailing twelve-month distribution yield (distributions paid over 12 months / price or NAV; "
                      "backward-looking)",
    DISTRIBUTION_YIELD: "Published distribution yield (issuer-defined distribution rate; backward-looking)",
    PORTFOLIO_YTM: "Portfolio average yield to maturity (holdings' yields, gross of fund expenses)",
}

FUND_YIELD_CONVENTIONS = (SEC_30DAY, SEC_7DAY, SEC_7DAY_EFFECTIVE, TTM_DISTRIBUTION, DISTRIBUTION_YIELD,
                          PORTFOLIO_YTM)

CASH_INPUT_CONVENTIONS = (BANK_APY, SEC_7DAY, SEC_7DAY_EFFECTIVE, EFFECTIVE_ANNUAL, TBILL_DISCOUNT, REALIZED_HPR)

EXACT = "exact"
ESTIMATE = "annualized_estimate"
UNSUPPORTED = "unsupported"
COMPARABLE_BASIS = "effective_annual_yield_percent"


@dataclass(frozen=True)
class Normalized:
    value: Decimal | None  # percent, effective annual basis
    comparability: str  # exact | annualized_estimate | unsupported
    note: str
    formula: str = ""  # the conversion with the actual numbers, for display

    @property
    def usable(self) -> bool:
        return self.value is not None


def _compound(rate_pct: Decimal, periods: Decimal) -> Decimal:
    """Effective annual yield (percent) of rate_pct compounded `periods` times a year."""
    growth = (Decimal(1) + rate_pct / Decimal(100) / periods) ** periods
    return (growth - Decimal(1)) * Decimal(100)


def _p(v: Decimal, places: int = 4) -> str:
    return f"{v.quantize(Decimal(1).scaleb(-places))}%"


def normalize(value_pct: Decimal, convention: str, maturity_months: int | None = None) -> Normalized:
    value_pct = D(value_pct)
    if convention in (BANK_APY, EFFECTIVE_ANNUAL):
        return Normalized(value_pct, EXACT,
                          "already an effective annual yield; variable rates can change at any time",
                          f"{_p(value_pct)} used as published (no conversion)")
    if convention == SEC_7DAY_EFFECTIVE:
        return Normalized(value_pct, ESTIMATE,
                          "7-day effective yield already compounds one week's income; it is an annualized "
                          "estimate that assumes the week's yield persists",
                          f"{_p(value_pct)} used as published (already compounded)")
    if convention == SEC_7DAY:
        v = _compound(value_pct, Decimal(365) / Decimal(7))
        return Normalized(v, ESTIMATE,
                          "7-day SEC yield compounded weekly to an effective annual estimate; assumes the "
                          "week's yield persists for a year",
                          f"(1 + {value_pct}%×7/365)^(365/7) − 1 = {_p(v)}")
    if convention == CMT_PAR:
        if maturity_months is None:
            return Normalized(None, UNSUPPORTED, "CMT conversion requires the maturity")
        if maturity_months <= 6 and 12 % maturity_months == 0:
            periods = Decimal(12 // maturity_months)
            how = f"rolled {periods}x a year at the same yield"
        else:
            periods = Decimal(2)
            how = "semiannual compounding (par coupon convention)"
        v = _compound(value_pct, periods)
        return Normalized(v, ESTIMATE,
                          f"bond-equivalent par yield converted to effective annual assuming {how}; "
                          "a benchmark, not an executable quote",
                          f"(1 + {value_pct}%/{periods})^{periods} − 1 = {_p(v)}")
    if convention == TBILL_DISCOUNT:
        return Normalized(None, UNSUPPORTED,
                          "bank discount yield needs days to maturity and price to convert; not compared")
    if convention == SEC_30DAY:
        v = _compound(value_pct, Decimal(2))
        return Normalized(v, ESTIMATE,
                          "30-day SEC yield is already net of fund expenses (do not subtract the expense ratio "
                          "again); the SEC formula compounds semiannually, so the effective annual figure is an "
                          "estimate that assumes the last 30 days' income rate persists. Not a total return",
                          f"(1 + {value_pct}%/2)^2 − 1 = {_p(v)}")
    if convention in (TTM_DISTRIBUTION, DISTRIBUTION_YIELD):
        return Normalized(None, UNSUPPORTED,
                          "distribution yields are backward-looking payouts (they can include capital gains or "
                          "return of capital) and are not expected returns; not converted")
    if convention == PORTFOLIO_YTM:
        return Normalized(None, UNSUPPORTED,
                          "portfolio average yield to maturity is gross of fund expenses and assumes holdings are "
                          "held to maturity; a fund has no maturity date; not converted")
    if convention == REALIZED_HPR:
        return Normalized(None, UNSUPPORTED, "realized holding-period return is backward-looking; not a yield")
    return Normalized(None, UNSUPPORTED, f"unknown yield convention {convention!r}")
