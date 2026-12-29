"""SYNTHETIC demonstration database.

`fixed-income-lab demo` builds a separate SQLite database filled with invented, deterministic data so a new user can
open every page (and the project can publish screenshots and a study guide) without downloading anything and without
redistributing third-party data. Nothing here is a market observation:

- The database carries a `demo_dataset` marker table. The web app shows a "synthetic demonstration data" banner on every
  page, and commands that fetch real data or write reports/exports refuse to run against it, so synthetic and real data
  never mix (see `refuse_if_demo`).
- `build` refuses to overwrite a database that is not itself a demo database.
- Every stored row uses the source reference `synthetic://demo`. Fund and cash names say "(demo)".

The paths are smooth random walks with a few stylised stress episodes (2008, 2011, 2016, 2020, 2022) so that curves,
spreads, drawdowns and the credit-cycle pages have something to show. They are not estimates of history.
"""

from __future__ import annotations

import math
import random
import sqlite3
from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fixed_income_lab.market import credit_ingest as ci
from fixed_income_lab.market import credit_series as cs
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.series import ALL_SERIES
from fixed_income_lab.research import cash as cash_mod
from fixed_income_lab.research import funds as fd
from fixed_income_lab.storage import db

REF = "synthetic://demo"
MARKER_TABLE = "demo_dataset"
NOTE = ("SYNTHETIC DEMONSTRATION DATA: invented, deterministic values for trying the app. Not market observations, "
        "not issuer data, not a forecast.")
START = date(2005, 1, 3)
SEED = 20260101
UNPUBLISHED = {"DGS2MO", "DGS4MO"}  # FRED does not publish these; the demo keeps that gap

# Stylised stress episodes: (peak date, width in business days, size). Shapes only.
EPISODES = ((date(2008, 12, 10), 160, Decimal("1.0")), (date(2011, 10, 4), 60, Decimal("0.35")),
            (date(2016, 2, 11), 80, Decimal("0.4")), (date(2020, 3, 23), 25, Decimal("0.7")),
            (date(2022, 10, 12), 90, Decimal("0.3")))


def is_demo(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (MARKER_TABLE,)).fetchone() \
        is not None


def is_demo_path(path: Path) -> bool:
    if not path.exists():
        return False
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return is_demo(conn)
    finally:
        conn.close()


class DemoDatabaseError(RuntimeError):
    pass


def refuse_if_demo(conn: sqlite3.Connection, action: str) -> None:
    if is_demo(conn):
        raise DemoDatabaseError(f"refusing to {action}: the configured database is the synthetic demo database. Unset "
                                "FIL_DB_PATH (or point it at your research database) to work with real data.")


def _d(x: float, places: str = "0.01") -> Decimal:
    """Round a generated float through its string form (the stored values are Decimal)."""
    return Decimal(f"{x:.6f}").quantize(Decimal(places))


def business_days(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if fr.is_business_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def _stress(days: list[date]) -> list[float]:
    idx = {d: i for i, d in enumerate(days)}
    out = [0.0] * len(days)
    for peak, width, size in EPISODES:
        p = idx.get(peak) or min(range(len(days)), key=lambda i: abs((days[i] - peak).days))
        for i in range(max(0, p - 3 * width), min(len(days), p + 3 * width)):
            out[i] += float(size) * math.exp(-0.5 * ((i - p) / width) ** 2)
    return out


def _treasury_paths(days: list[date], rng: random.Random) -> tuple[list[float], list[float], list[float]]:
    """Short rate, 10Y−3M slope and breakeven (percent), as mean-reverting random walks."""
    short, slope, be = 2.2, 1.5, 2.3
    s_out, sl_out, be_out = [], [], []
    stress = _stress(days)
    for i, _ in enumerate(days):
        short += 0.004 * (2.5 - short) + rng.gauss(0, 0.035) - 0.02 * stress[i]
        short = max(short, 0.05)
        slope += 0.006 * (1.4 - slope) + rng.gauss(0, 0.025) + 0.01 * stress[i]
        be += 0.01 * (2.3 - be) + rng.gauss(0, 0.012) - 0.01 * stress[i]
        s_out.append(short)
        sl_out.append(slope)
        be_out.append(be)
    return s_out, sl_out, be_out


def nominal_yield(short: float, slope: float, months: int) -> float:
    shape = (1 - math.exp(-months / 40)) / (1 - math.exp(-120 / 40))
    return max(short + slope * shape, 0.01)


def _seed_treasury(conn: sqlite3.Connection, days: list[date], paths, at: datetime) -> None:
    short, slope, be = paths
    for spec in ALL_SERIES:
        if spec.series_id in UNPUBLISHED:
            db.set_availability(conn, spec, "unavailable", "demo: not published by the source", at)
            continue
        db.set_availability(conn, spec, "available", "demo", at)
        rows = []
        for i, d in enumerate(days):
            y = nominal_yield(short[i], slope[i], spec.maturity_months)
            rows.append((d, _d(y - be[i] if spec.is_real else y)))
        db.upsert_observations(conn, spec, rows, REF, at)
        db.record_run(conn, run_type="backfill", source=spec.source, series_id=spec.series_id, transport="demo",
                      started_at=db.iso(at), finished_at=db.iso(at), status="success", rows_received=len(rows),
                      rows_inserted=len(rows), rows_revised=0, latest_observation_date=days[-1].isoformat(),
                      request_reference=REF, error=None)


# OAS level (percent) and stress sensitivity per ICE series.
OAS = {"BAMLC0A0CM": (1.1, 2.4), "BAMLC0A1CAAA": (0.55, 1.0), "BAMLC0A2CAA": (0.7, 1.4), "BAMLC0A3CA": (0.95, 2.0),
       "BAMLC0A4CBBB": (1.35, 3.0), "BAMLH0A0HYM2": (3.8, 9.0), "BAMLH0A1HYBB": (2.6, 6.0),
       "BAMLH0A2HYB": (3.9, 9.5), "BAMLH0A3HYC": (9.0, 22.0)}
EY_OF = {"BAMLC0A0CMEY": "BAMLC0A0CM", "BAMLC0A1CAAAEY": "BAMLC0A1CAAA", "BAMLC0A4CBBBEY": "BAMLC0A4CBBB",
         "BAMLH0A0HYM2EY": "BAMLH0A0HYM2", "BAMLH0A1HYBBEY": "BAMLH0A1HYBB", "BAMLH0A2HYBEY": "BAMLH0A2HYB",
         "BAMLH0A3HYCEY": "BAMLH0A3HYC"}
TR_OF = {"BAMLCC0A0CMTRIV": ("BAMLC0A0CM", 7.0), "BAMLHYH0A0HYM2TRIV": ("BAMLH0A0HYM2", 4.0)}


def _seed_credit(conn: sqlite3.Connection, days: list[date], paths, rng: random.Random, at: datetime) -> None:
    short, slope, _ = paths
    stress = _stress(days)
    ci.register(conn)
    noise = 0.0
    oas: dict[str, list[float]] = {k: [] for k in OAS}
    for i in range(len(days)):
        noise += 0.02 * (0 - noise) + rng.gauss(0, 0.03)
        for k, (lvl, beta) in OAS.items():
            oas[k].append(max(lvl * (1 + noise * 0.4) + beta * stress[i], 0.05))
    y7 = [nominal_yield(short[i], slope[i], 84) for i in range(len(days))]
    y10 = [nominal_yield(short[i], slope[i], 120) for i in range(len(days))]
    y20 = [nominal_yield(short[i], slope[i], 240) for i in range(len(days))]
    ice_start = days[-1] - timedelta(days=3 * 365)  # like FRED's rolling ~3-year ICE window
    for spec in cs.CREDIT_SERIES:
        sid = spec.series_id
        if sid in OAS:
            vals = oas[sid]
        elif sid in EY_OF:
            vals = [y7[i] + oas[EY_OF[sid]][i] for i in range(len(days))]
        elif sid in TR_OF:
            base, dur = TR_OF[sid]
            v, vals = 400.0, []
            for i in range(len(days)):
                if i:
                    dy = (y7[i] + oas[base][i]) - (y7[i - 1] + oas[base][i - 1])
                    v *= 1 + (y7[i - 1] + oas[base][i - 1]) / 100 / 252 - dur * dy / 100
                vals.append(v)
        elif sid == "DAAA":
            vals = [y20[i] + 0.6 + 0.4 * stress[i] for i in range(len(days))]
        elif sid == "DBAA":
            vals = [y20[i] + 1.5 + 1.6 * stress[i] for i in range(len(days))]
        elif sid == "AAA10Y":
            vals = [y20[i] + 0.6 + 0.4 * stress[i] - y10[i] for i in range(len(days))]
        elif sid == "BAA10Y":
            vals = [y20[i] + 1.5 + 1.6 * stress[i] - y10[i] for i in range(len(days))]
        else:
            continue
        rows = [(d, _d(vals[i])) for i, d in enumerate(days) if spec.provider != cs.ICE or d >= ice_start]
        ci.upsert(conn, spec, rows, REF, at)


# Demo fund characteristics: duration (years), yield spread over the matching Treasury (percent), expense ratio,
# Treasury maturity (months) used for the yield, credit-spread series used for returns, credit breakdown.
FUNDS = {
    "SGOV": (Decimal("0.08"), 0.0, "0.09", 3, None, None),
    "BIL": (Decimal("0.11"), -0.05, "0.1356", 2, None, None),
    "TFLO": (Decimal("0.01"), 0.05, "0.15", 3, None, None),
    "SHY": (Decimal("1.85"), 0.0, "0.15", 24, None, None),
    "IEF": (Decimal("7.05"), 0.0, "0.15", 84, None, None),
    "TLT": (Decimal("15.8"), 0.0, "0.15", 240, None, None),
    "TIP": (Decimal("6.6"), -2.2, "0.18", 84, None, None),
    "AGG": (Decimal("5.95"), 0.35, "0.03", 72, "BAMLC0A0CM", [("AAA Rated", "72.0"), ("AA Rated", "3.0"),
                                                               ("A Rated", "12.0"), ("BBB Rated", "13.0")]),
    "LQD": (Decimal("8.2"), 1.0, "0.14", 120, "BAMLC0A0CM", [("AAA Rated", "2.0"), ("AA Rated", "7.0"),
                                                             ("A Rated", "40.0"), ("BBB Rated", "51.0")]),
    "HYG": (Decimal("3.2"), 3.6, "0.49", 48, "BAMLH0A0HYM2", [("BBB Rated", "1.0"), ("BB Rated", "52.0"),
                                                              ("B Rated", "35.0"), ("CCC Rated", "11.0"),
                                                              ("Not Rated", "1.0")]),
    "JNK": (Decimal("3.3"), 3.8, "0.40", 48, "BAMLH0A0HYM2", [("BB Rated", "48.0"), ("B Rated", "38.0"),
                                                              ("CCC Rated", "13.0"), ("Not Rated", "1.0")]),
    "NYF": (Decimal("7.0"), -0.6, "0.09", 120, None, [("AAA Rated", "20.0"), ("AA Rated", "62.0"),
                                                      ("A Rated", "16.0"), ("BBB Rated", "2.0")]),
}


def _month_end_indices(days: list[date]) -> list[int]:
    return [i for i in range(len(days)) if i + 1 == len(days) or days[i + 1].month != days[i].month]


def _seed_funds(conn: sqlite3.Connection, days: list[date], paths, at: datetime, universe: fd.Universe) -> None:
    short, slope, _ = paths
    stress = _stress(days)
    me = [i for i in _month_end_indices(days) if days[i] >= date(2010, 12, 31)]
    as_of = days[-1]
    for ticker, (dur, spread, er, months, oas_id, ratings) in FUNDS.items():
        if ticker not in universe.funds:
            continue
        beta = OAS.get(oas_id, (0, 0))[1] if oas_id else 0.0
        y = [nominal_yield(short[i], slope[i], months) + spread + 0.4 * beta * stress[i] for i in range(len(days))]
        v, idx = 10000.0, []
        for k, i in enumerate(me):
            if k:
                j = me[k - 1]
                v *= 1 + y[j] / 100 / 12 - float(dur) * (y[i] - y[j]) / 100 - float(er) / 100 / 12
            mday = date(days[i].year, days[i].month, monthrange(days[i].year, days[i].month)[1])
            idx.append((min(mday, as_of) if k == len(me) - 1 else mday, _d(v, "0.000001")))
        snap = fd.FundSnapshot(ticker=ticker, source="DEMO", source_reference=REF,
                               return_index_basis="synthetic_demo_total_return")
        snap.return_index = idx

        def ob(field: str, value: str, d: date = as_of, ticker: str = ticker) -> fd.ObservationIn:
            return fd.ObservationIn(ticker=ticker, field=field, value=value, as_of_date=d, source="DEMO",
                                    source_reference=REF, verification_status="user_assumption",
                                    notes="synthetic demonstration value")
        snap.observations += [ob("name", f"{ticker} demo fund (synthetic data)"), ob("expense_ratio_pct", er),
                              ob("inception_date", "2010-12-31"), ob("sec_yield_30d_pct", str(_d(y[-1] - float(er)))),
                              ob("nav", "100.00")]
        if dur >= Decimal("0.05"):
            snap.observations.append(ob("effective_duration_years", str(dur)))
        if ratings:
            snap.breakdowns = [("credit_quality", as_of, lab, Decimal(w)) for lab, w in ratings]
        fd.store_snapshot(conn, snap, at)


def _seed_cash(conn: sqlite3.Connection, as_of: date) -> None:
    rows = [
        dict(provider="Demo Bank", product_name="High-Yield Savings (demo)", category="high_yield_savings",
             published_yield="3.80", yield_convention="bank_apy"),
        dict(provider="Demo Bank", product_name="Everyday Savings (demo)", category="bank_savings",
             published_yield="0.40", yield_convention="bank_apy"),
        dict(provider="Demo Brokerage", product_name="Treasury Money Fund (demo)", category="treasury_mmf",
             published_yield="3.95", yield_convention="sec_7day_yield", state_tax_treatment="unknown",
             local_tax_treatment="unknown"),
        dict(provider="Demo Brokerage", product_name="Cash Sweep (demo)", category="cash_sweep",
             published_yield="3.60", yield_convention="bank_apy"),
    ]
    for r in rows:
        cash_mod.add_observation(conn, cash_mod.CashObservationIn(
            **r, observation_date=as_of.isoformat(), source_reference=f"{REF} (invented rate)",
            verification_status="published_source", notes="synthetic demonstration rate"))
    cash_mod.set_product(conn, "Demo Brokerage", "Cash Sweep (demo)", role="personal_holding",
                         liquidity_requirement="same-day access (demo)")
    cash_mod.add_balance(conn, cash_mod.BalanceIn(provider="Demo Brokerage", product_name="Cash Sweep (demo)",
                                                  balance_usd="5000", as_of_date=as_of.isoformat(),
                                                  source_reference=f"{REF} (invented balance)"))


def build(path: Path, universe: fd.Universe, end: date | None = None) -> dict[str, int]:
    """Create (or recreate) the demo database at `path`. Refuses to touch a non-demo database."""
    if path.exists() and not is_demo_path(path):
        raise DemoDatabaseError(f"{path} exists and is not a demo database; refusing to overwrite it")
    if path.exists():
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    end = end or date.today() - timedelta(days=1)
    while not fr.is_business_day(end):
        end -= timedelta(days=1)
    days = business_days(START, end)
    rng = random.Random(SEED)
    at = datetime.now(UTC)
    conn = db.connect(path)
    try:
        db.init_db(conn)
        conn.execute(f"CREATE TABLE {MARKER_TABLE} (created_at TEXT NOT NULL, note TEXT NOT NULL)")
        conn.execute(f"INSERT INTO {MARKER_TABLE} VALUES (?, ?)", (db.iso(at), NOTE))
        paths = _treasury_paths(days, rng)
        _seed_treasury(conn, days, paths, at)
        _seed_credit(conn, days, paths, rng, at)
        _seed_funds(conn, days, paths, at, universe)
        _seed_cash(conn, days[-1])
        conn.commit()
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("observations", "credit_observations", "fund_return_index", "cash_observations")}
    finally:
        conn.close()
    return counts
