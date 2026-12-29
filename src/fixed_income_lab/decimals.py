"""Exact decimal helpers. Floats are rejected so binary rounding never enters a rate or amount."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, getcontext

getcontext().prec = 34

CENT = Decimal("0.01")
BPS_PER_PERCENT = Decimal(100)


def D(value: object) -> Decimal:
    """Convert str/int/Decimal to Decimal. Floats and bools are refused."""
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"refusing to convert {type(value).__name__} {value!r} to Decimal; pass a string")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        text = value.strip().rstrip("%").strip()
        if not text:
            raise ValueError("empty decimal string")
        return Decimal(text)
    raise TypeError(f"cannot convert {type(value).__name__} to Decimal")


def D_or_none(value: object) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return D(value)


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def pct_diff_bps(a: Decimal, b: Decimal) -> Decimal:
    """(a - b) expressed in basis points, both inputs in percent."""
    return (a - b) * BPS_PER_PERCENT


def fmt(value: Decimal | None, places: int = 2, suffix: str = "") -> str:
    """Display formatting only; never feed the result back into calculations."""
    if value is None:
        return "—"
    q = Decimal(1).scaleb(-places)
    return f"{value.quantize(q, rounding=ROUND_HALF_UP):,}{suffix}"


def to_str(value: Decimal | None, places: int | None = None) -> str | None:
    """Serialize a Decimal as a plain (non-exponent) string, optionally quantized."""
    if value is None:
        return None
    if places is not None:
        value = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return format(value, "f")
