"""Hypothetical credit risk premium arithmetic (v0.5). Every input is a user assumption.

    expected annual credit loss (EL) = annual default probability × (1 − recovery rate)
    loss given default (LGD)         = 1 − recovery rate
    residual spread                  = credit spread − EL
    breakeven default probability    = credit spread ÷ (1 − recovery rate)

All rates in percent, spreads in basis points (1% = 100 bps). The residual spread is NOT expected profit: it is what
remains of the spread after this simple loss model, and it may compensate for liquidity, uncertainty, systematic
(recession-correlated) default risk, mark-to-market risk, embedded options, model error and other premiums. The
breakeven default probability is the default rate at which modeled loss equals the spread under the stated
recovery; it is arithmetic, not an estimate of actual default risk. No default probability is inferred from a rating
or from an observed spread.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

HUNDRED = Decimal(100)
BPS = Decimal(10000)


@dataclass(frozen=True)
class PremiumInputs:
    spread_bps: Decimal
    default_probability_pct: Decimal
    recovery_pct: Decimal
    amount_usd: Decimal
    spread_source: str = "user assumption"

    def __post_init__(self) -> None:
        if not Decimal(0) <= self.default_probability_pct <= HUNDRED:
            raise ValueError("default probability must be between 0 and 100%")
        if not Decimal(0) <= self.recovery_pct <= HUNDRED:
            raise ValueError("recovery rate must be between 0 and 100%")
        if self.amount_usd < 0:
            raise ValueError("amount must not be negative")


@dataclass(frozen=True)
class PremiumResult:
    inputs: PremiumInputs
    lgd_pct: Decimal
    expected_loss_bps: Decimal
    residual_bps: Decimal
    breakeven_pd_pct: Decimal | None
    spread_usd: Decimal
    expected_loss_usd: Decimal
    residual_usd: Decimal


def premium(i: PremiumInputs) -> PremiumResult:
    lgd = HUNDRED - i.recovery_pct
    el_bps = i.default_probability_pct * lgd  # (pd% × lgd%) / 100 % = pd × lgd bps
    residual = i.spread_bps - el_bps
    breakeven = i.spread_bps / lgd if lgd > 0 else None  # (bps / lgd%) = % default probability
    return PremiumResult(i, lgd, el_bps, residual, breakeven, i.amount_usd * i.spread_bps / BPS,
                         i.amount_usd * el_bps / BPS, i.amount_usd * residual / BPS)


def sensitivity(i: PremiumInputs, pds: tuple[Decimal, ...], recoveries: tuple[Decimal, ...]
                ) -> list[tuple[Decimal, list[Decimal]]]:
    """Residual spread (bps) for each default probability (rows) × recovery rate (columns)."""
    return [(pd, [i.spread_bps - pd * (HUNDRED - r) for r in recoveries]) for pd in pds]


DEFAULT_PDS = tuple(Decimal(x) for x in ("0.1", "0.5", "1", "2", "3", "5", "8"))
DEFAULT_RECOVERIES = tuple(Decimal(x) for x in ("20", "30", "40", "50", "60"))
NOT_PROFIT = ("The residual spread is not expected profit. It is what is left of the spread after modeled expected "
              "default losses, and may compensate for liquidity risk, uncertainty about default rates, systematic "
              "(recession-correlated) credit risk, mark-to-market risk, embedded options, model error and other risk "
              "premiums. Defaults cluster in recessions, so a single annual probability understates tail losses.")
