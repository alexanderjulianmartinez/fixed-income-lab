"""Combined government-yield and credit-spread scenarios for bond funds (v0.5). Hypothetical, first order, price only.

    estimated price change (%) = −rate duration × Δ government yield − spread duration × Δ credit spread

with changes in decimal form (100 bps = 0.01), so a duration of 7 and a +100 bps move give −7%. Rate duration is the
fund's published duration (effective or option-adjusted, as labelled). No source used here publishes a spread
duration, so for corporate funds the same published duration is used as an explicitly labelled approximation of
spread duration. Treasury funds get no spread term. Aggregate and municipal funds get no spread term because their
holdings are mixed and spread duration is not published: their spread sensitivity is "not estimated", never zero by
assumption. Defaults, convexity, curve-shape changes and income are excluded.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

HUNDRED = Decimal(100)
BPS = Decimal(10000)

TREASURY_CATEGORIES = ("treasury_bill", "floating_rate_treasury", "short_treasury", "intermediate_treasury",
                       "long_treasury", "tips")
SPREAD_FOR_CATEGORY = {"ig_corporate": "ig", "high_yield": "hy"}


@dataclass(frozen=True)
class Scenario:
    key: str
    name: str
    government_bps: Decimal
    ig_spread_bps: Decimal
    hy_spread_bps: Decimal
    description: str = ""


@dataclass(frozen=True)
class FundEffect:
    ticker: str
    category: str
    rate_duration: Decimal | None
    rate_duration_label: str
    spread_duration: Decimal | None
    spread_basis: str  # what spread change applies and how spread duration was obtained
    rate_effect_pct: Decimal | None
    spread_effect_pct: Decimal | None
    total_pct: Decimal | None
    notes: tuple[str, ...]


def price_change(duration: Decimal, change_bps: Decimal) -> Decimal:
    """−D × Δy with Δy in decimal (bps / 10,000), returned in percent."""
    return -duration * (change_bps / BPS) * HUNDRED


def fund_effect(ticker: str, category: str, duration: Decimal | None, duration_label: str, sc: Scenario
                ) -> FundEffect:
    notes: list[str] = []
    if category in ("money_market", "equity_reference"):
        return FundEffect(ticker, category, None, "", None, "not applicable", None, None, None,
                          ("Not analysed with duration scenarios.",))
    if duration is None:
        return FundEffect(ticker, category, None, "", None, "no published duration", None, None, None,
                          ("No published duration observed: no estimate (never inferred from the fund's name).",))
    rate = price_change(duration, sc.government_bps)
    spread_d: Decimal | None = None
    spread_eff: Decimal | None = None
    if category in TREASURY_CATEGORIES:
        basis = "none (Treasury holdings)"
        spread_eff = Decimal(0)
        if category == "tips":
            notes.append("TIPS duration measures real-yield sensitivity; applying a nominal yield change assumes "
                         "breakeven inflation is unchanged.")
    elif category in SPREAD_FOR_CATEGORY:
        seg = SPREAD_FOR_CATEGORY[category]
        change = sc.ig_spread_bps if seg == "ig" else sc.hy_spread_bps
        spread_d = duration
        spread_eff = price_change(duration, change)
        basis = (f"{seg.upper()} spread change {change:+} bps × published {duration_label.lower()} used as an "
                 "approximation of spread duration")
        notes.append("Spread duration is not published by the source; the published duration is used as an "
                     "approximation. The fund's bonds will not all move with the index spread.")
    else:
        basis = "not estimated (mixed holdings; spread duration not published)"
        notes.append("Spread sensitivity not estimated for this category, so no total is shown; the rate effect "
                     "is shown alone.")
    total = rate + spread_eff if spread_eff is not None else None
    return FundEffect(ticker, category, duration, duration_label, spread_d, basis, rate, spread_eff, total,
                      tuple(notes))


def parse_scenarios(raw: list[dict]) -> list[Scenario]:
    return [Scenario(str(r["key"]), str(r["name"]), Decimal(str(r["government_bps"])),
                     Decimal(str(r["ig_spread_bps"])), Decimal(str(r["hy_spread_bps"])), str(r.get("description", "")))
            for r in raw]


LIMITS = ("First-order, price-only estimates: defaults, convexity, curve-shape changes, liquidity and income are "
          "excluded. Scenarios are hypothetical illustrations, not forecasts. Bonds within an index do not all "
          "experience the same spread change.")


def fund_effects(views: dict, sc: Scenario, tickers: tuple[str, ...]) -> list[FundEffect]:
    """Effects for the selected funds from the fund desk views (published duration and its label)."""
    out = []
    for t in tickers:
        v = views.get(t)
        if v is None:
            continue
        dur = v.duration
        out.append(fund_effect(t, v.fund.category, Decimal(dur.value) if dur else None,
                               dur.spec.label if dur else "", sc))
    return out
