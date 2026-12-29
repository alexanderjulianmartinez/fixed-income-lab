"""Manual CSV imports of fund prices and distributions, with explicit provenance."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fixed_income_lab.research import funds as fd


def _csv_rows(text: str, columns: tuple[str, ...]) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or not set(columns) <= {c.strip().lower() for c in reader.fieldnames}:
        raise ValueError(f"CSV needs the columns {', '.join(columns)}")
    return [{k.strip().lower(): (v or "").strip() for k, v in r.items() if k} for r in reader]


def _dec(v: str, what: str) -> Decimal:
    try:
        return Decimal(v.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"{what}: not a number: {v!r}") from exc


def import_prices(conn: sqlite3.Connection, ticker: str, text: str, price_type: str, source: str, reference: str,
                  now: datetime) -> fd.StoreCounts:
    """CSV with columns date,value (unadjusted NAV or market close). Blank values are skipped (missing stays
    missing)."""
    if not source or not reference:
        raise ValueError("a source name and a source reference are required")
    rows = []
    for r in _csv_rows(text, ("date", "value")):
        if not r["value"]:
            continue
        rows.append((date.fromisoformat(r["date"]), _dec(r["value"], r["date"])))
    snap = fd.FundSnapshot(ticker=ticker.upper(), source=source, source_reference=reference, prices=rows,
                           price_type=price_type)
    return fd.store_snapshot(conn, snap, now)["prices"]


def import_distributions(conn: sqlite3.Connection, ticker: str, text: str, source: str, reference: str,
                         now: datetime) -> fd.StoreCounts:
    """CSV with columns ex_date,total (per-share cash distribution)."""
    if not source or not reference:
        raise ValueError("a source name and a source reference are required")
    rows = [fd.DistributionRow(date.fromisoformat(r["ex_date"]), _dec(r["total"], r["ex_date"]))
            for r in _csv_rows(text, ("ex_date", "total")) if r["total"]]
    snap = fd.FundSnapshot(ticker=ticker.upper(), source=source, source_reference=reference, distributions=rows)
    return fd.store_snapshot(conn, snap, now)["distributions"]
