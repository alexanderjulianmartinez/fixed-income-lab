"""Modeled direct-Treasury strategies built from stored official Treasury par yields.

A Treasury yield series is NOT a total-return index. These models turn yields into returns under explicit,
documented assumptions, and their output is always labelled "modeled", never mixed with observed fund performance.
Only one source is used per model (the US Treasury par yield series named in ``config/funds.toml``); missing dates
are never filled from another source.

* ``bill_accrual`` (rolling 3-month bill): from each observation date to the next, capital accrues at that date's
  par yield, simple interest on an actual/365 basis: ``I_next = I × (1 + y/100 × days/365)``. The rate observed on a
  business day applies until the next observation (the modeled position is held over weekends and holidays). It
  ignores the bill's discount pricing, bid/ask costs and taxes.
* ``par_bond_roll`` (constant-maturity N-year Treasury): at each month-end observation buy a par bond (coupon = that
  yield, N years, semiannual); at the next month-end reprice it at the new N-year yield with maturity shortened by
  the elapsed days/365.25, dirty price including accrued coupon (valuation engine), then roll. Ignores the curve's
  roll-down between N and N − 1 month maturities and transaction costs.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from fixed_income_lab.research.fund_performance import Point, Series, make_series, to_month_end
from fixed_income_lab.research.funds import ModeledConfig
from fixed_income_lab.storage.db import observations_for
from fixed_income_lab.valuation import bonds

BASE = Decimal(10000)
DAYS_PER_YEAR = Decimal("365.25")


def bill_accrual(yields: list[Point], base: Decimal = BASE) -> list[Point]:
    if len(yields) < 2:
        return []
    out = [(yields[0][0], base)]
    for (d0, y0), (d1, _) in zip(yields, yields[1:], strict=False):
        out.append((d1, out[-1][1] * (1 + y0 / 100 * Decimal((d1 - d0).days) / 365)))
    return out


def par_bond_roll(yields: list[Point], tenor_years: int, base: Decimal = BASE) -> list[Point]:
    me = to_month_end(yields)
    if len(me) < 2:
        return []
    out = [(me[0][0], base)]
    for (d0, y0), (d1, y1) in zip(me, me[1:], strict=False):
        held = Decimal((d1 - d0).days) / DAYS_PER_YEAR
        bond = bonds.Bond(Decimal(100), y0, Decimal(tenor_years) - held, 2)
        out.append((d1, out[-1][1] * bonds.dirty_price(bond, y1) / 100))
    return out


ASSUMPTIONS = {
    "bill_accrual": "Modeled: capital accrues daily at the latest official 3-month par yield (simple, actual/365), "
                    "rolled continuously; no discount pricing, costs or taxes. Not an executable strategy.",
    "par_bond_roll": "Modeled: a par Treasury bond at the month-end official par yield, repriced one month later at "
                     "the new yield (dirty price, semiannual coupons), then rolled; no roll-down, costs or taxes.",
}


def modeled_series(conn: sqlite3.Connection, cfg: ModeledConfig) -> Series | None:
    yields = [(d, v) for d, v in observations_for(conn, cfg.series_id) if v is not None]
    pts = bill_accrual(yields) if cfg.kind == "bill_accrual" else par_bond_roll(yields, int(cfg.tenor_years or 0))
    return make_series(cfg.key, cfg.label, "modeled_total_return", pts, f"US_TREASURY {cfg.series_id} (modeled)",
                       ASSUMPTIONS[cfg.kind])
