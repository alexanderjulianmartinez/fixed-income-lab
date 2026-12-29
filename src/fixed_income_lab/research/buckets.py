"""Manually configured capital buckets: future capital needs for maturity matching.

Buckets are research inputs. Templates are optional starting points with no amounts; nothing is reserved or
allocated automatically, and an amount is hypothetical unless marked actual by the user. A planned amount
(e.g. an emergency fund) is never assumed to be funded.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from fixed_income_lab.decimals import D
from fixed_income_lab.research.ladders import Requirement
from fixed_income_lab.storage import db

TEMPLATES: dict[str, tuple[str, str]] = {
    "operating_liquidity": ("Operating liquidity", "Day-to-day spending buffer available immediately"),
    "emergency_reserves": ("Emergency reserves", "Unplanned expenses or income interruption"),
    "tax_reserve": ("Tax reserve", "Estimated or year-end tax payments"),
    "travel": ("Travel", "Planned trips"),
    "planned_purchase": ("Planned purchase", "Equipment, vehicle or other planned purchases"),
    "investment_opportunity_reserve": ("Investment opportunity reserve", "Capital kept ready for opportunities"),
    "home_purchase": ("Home purchase", "Down payment and closing costs"),
}


class BucketIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str
    purpose: str = ""
    amount_usd: Decimal
    amount_basis: Literal["hypothetical", "actual"] = "hypothetical"
    earliest_withdrawal_date: date | None = None
    required_date: date | None = None
    min_immediate_liquidity_usd: Decimal = Decimal(0)
    early_liquidation_acceptable: bool = False
    notes: str = ""

    @field_validator("amount_usd", "min_immediate_liquidity_usd", mode="before")
    @classmethod
    def _dec(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return Decimal(0)
        return D(v.replace(",", "") if isinstance(v, str) else v)

    @field_validator("earliest_withdrawal_date", "required_date", mode="before")
    @classmethod
    def _date(cls, v):
        return None if v in ("", None) else v

    @model_validator(mode="after")
    def _check(self) -> BucketIn:
        if not self.name:
            raise ValueError("name is required")
        if self.amount_usd < 0 or self.min_immediate_liquidity_usd < 0:
            raise ValueError("amounts cannot be negative")
        if self.earliest_withdrawal_date and self.required_date and self.earliest_withdrawal_date > self.required_date:
            raise ValueError("earliest withdrawal date must not be after the expected requirement date")
        return self


@dataclass(frozen=True)
class Bucket:
    id: int
    name: str
    purpose: str
    amount_usd: Decimal
    amount_basis: str
    earliest_withdrawal_date: date | None
    required_date: date | None
    min_immediate_liquidity_usd: Decimal
    early_liquidation_acceptable: bool
    notes: str


def save_bucket(conn: sqlite3.Connection, b: BucketIn) -> int:
    conn.execute(
        """INSERT INTO capital_buckets (name, purpose, amount_usd, amount_basis, earliest_withdrawal_date,
               required_date, min_immediate_liquidity_usd, early_liquidation_acceptable, notes, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT (name) DO UPDATE SET purpose=excluded.purpose, amount_usd=excluded.amount_usd,
               amount_basis=excluded.amount_basis, earliest_withdrawal_date=excluded.earliest_withdrawal_date,
               required_date=excluded.required_date,
               min_immediate_liquidity_usd=excluded.min_immediate_liquidity_usd,
               early_liquidation_acceptable=excluded.early_liquidation_acceptable, notes=excluded.notes,
               updated_at=excluded.updated_at""",
        (b.name, b.purpose, format(b.amount_usd, "f"), b.amount_basis,
         b.earliest_withdrawal_date.isoformat() if b.earliest_withdrawal_date else None,
         b.required_date.isoformat() if b.required_date else None, format(b.min_immediate_liquidity_usd, "f"),
         int(b.early_liquidation_acceptable), b.notes, db.iso(db.utcnow())))
    conn.commit()
    return conn.execute("SELECT id FROM capital_buckets WHERE name=?", (b.name,)).fetchone()[0]


def delete_bucket(conn: sqlite3.Connection, bucket_id: int) -> bool:
    cur = conn.execute("DELETE FROM capital_buckets WHERE id=?", (bucket_id,))
    conn.commit()
    return cur.rowcount > 0


def list_buckets(conn: sqlite3.Connection) -> list[Bucket]:
    def d(v):
        return date.fromisoformat(v) if v else None

    return [Bucket(r["id"], r["name"], r["purpose"], Decimal(r["amount_usd"]), r["amount_basis"],
                   d(r["earliest_withdrawal_date"]), d(r["required_date"]), Decimal(r["min_immediate_liquidity_usd"]),
                   bool(r["early_liquidation_acceptable"]), r["notes"])
            for r in conn.execute("SELECT * FROM capital_buckets ORDER BY COALESCE(required_date, '9999'), name")]


def total_min_liquidity(buckets: list[Bucket]) -> Decimal:
    return sum((b.min_immediate_liquidity_usd for b in buckets), Decimal(0))


def requirements_from(buckets: list[Bucket]) -> list[Requirement]:
    """Buckets with an amount and a date become requirements at their expected date (earliest date also checked)."""
    return [Requirement(b.name, b.amount_usd, b.required_date or b.earliest_withdrawal_date,
                        f"bucket_{b.amount_basis}", b.earliest_withdrawal_date, b.early_liquidation_acceptable)
            for b in buckets if b.amount_usd > 0 and (b.required_date or b.earliest_withdrawal_date)]
