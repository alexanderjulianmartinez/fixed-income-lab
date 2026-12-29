"""SQLite storage. Decimals are stored as TEXT; dates as ISO strings; timestamps as UTC ISO strings.

Tables:
- series: the configured universe and whether the source actually publishes each series.
- observations: one row per (source, series, observation date). value NULL = published without a value.
- observation_revisions: append-only record of any source revision to a stored value.
- ingestion_runs: every request outcome (success / failed / unavailable) for provenance and freshness.
- cash_observations: append-only manually entered cash product rates.
- cash_products: per-product metadata the user can update (role, personal liquidity requirement).
- cash_balances: append-only manually entered balances for personal holdings.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fixed_income_lab.market.series import ALL_SERIES, SeriesSpec

SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
    source TEXT NOT NULL,
    series_id TEXT NOT NULL,
    benchmark_id TEXT NOT NULL,
    category TEXT NOT NULL,
    maturity_months INTEGER NOT NULL,
    unit TEXT NOT NULL,
    yield_convention TEXT NOT NULL,
    source_url TEXT NOT NULL,
    availability TEXT NOT NULL DEFAULT 'unverified' CHECK (availability IN ('unverified','available','unavailable')),
    availability_checked_at TEXT,
    availability_detail TEXT,
    PRIMARY KEY (source, series_id)
);

CREATE TABLE IF NOT EXISTS observations (
    source TEXT NOT NULL,
    series_id TEXT NOT NULL,
    category TEXT NOT NULL,
    maturity_months INTEGER NOT NULL,
    observation_date TEXT NOT NULL,
    value TEXT,
    unit TEXT NOT NULL,
    yield_convention TEXT NOT NULL,
    quality_status TEXT NOT NULL CHECK (quality_status IN ('observed','missing')),
    source_reference TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    revised_at TEXT,
    PRIMARY KEY (source, series_id, observation_date),
    CHECK ((value IS NULL) = (quality_status = 'missing'))
);

CREATE TABLE IF NOT EXISTS observation_revisions (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    series_id TEXT NOT NULL,
    observation_date TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    source_reference TEXT NOT NULL,
    revised_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    id INTEGER PRIMARY KEY,
    run_type TEXT NOT NULL,
    source TEXT NOT NULL,
    series_id TEXT NOT NULL,
    transport TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('success','failed','unavailable')),
    rows_received INTEGER NOT NULL DEFAULT 0,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    rows_revised INTEGER NOT NULL DEFAULT 0,
    latest_observation_date TEXT,
    request_reference TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS cash_observations (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    published_yield TEXT NOT NULL,
    yield_convention TEXT NOT NULL,
    observation_date TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    expense_treatment TEXT NOT NULL,
    federal_tax_treatment TEXT NOT NULL,
    state_tax_treatment TEXT NOT NULL,
    local_tax_treatment TEXT NOT NULL,
    state_taxable_fraction TEXT,
    local_taxable_fraction TEXT,
    tax_treatment_basis TEXT NOT NULL,
    deposit_insurance TEXT NOT NULL,
    liquidity TEXT NOT NULL,
    minimum_balance_usd TEXT,
    notes TEXT NOT NULL DEFAULT '',
    entered_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cash_products (
    provider TEXT NOT NULL,
    product_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('personal_holding','external_comparison','acceptance_test')),
    liquidity_requirement TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, product_name)
);

CREATE TABLE IF NOT EXISTS cash_balances (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    product_name TEXT NOT NULL,
    balance_usd TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    entered_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS cash_balances_no_update BEFORE UPDATE ON cash_balances
BEGIN SELECT RAISE(ABORT, 'cash_balances is append-only: record a new balance instead'); END;
CREATE TRIGGER IF NOT EXISTS cash_balances_no_delete BEFORE DELETE ON cash_balances
BEGIN SELECT RAISE(ABORT, 'cash_balances is append-only'); END;

-- v0.3: manually configured capital buckets (editable configuration, not history; amounts are never
-- reserved automatically).
CREATE TABLE IF NOT EXISTS capital_buckets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    purpose TEXT NOT NULL DEFAULT '',
    amount_usd TEXT NOT NULL,
    amount_basis TEXT NOT NULL CHECK (amount_basis IN ('hypothetical','actual')),
    earliest_withdrawal_date TEXT,
    required_date TEXT,
    min_immediate_liquidity_usd TEXT NOT NULL DEFAULT '0',
    early_liquidation_acceptable INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS cash_observations_no_update BEFORE UPDATE ON cash_observations
BEGIN SELECT RAISE(ABORT, 'cash_observations is append-only: add a new observation instead'); END;
CREATE TRIGGER IF NOT EXISTS cash_observations_no_delete BEFORE DELETE ON cash_observations
BEGIN SELECT RAISE(ABORT, 'cash_observations is append-only'); END;
CREATE TRIGGER IF NOT EXISTS revisions_no_update BEFORE UPDATE ON observation_revisions
BEGIN SELECT RAISE(ABORT, 'observation_revisions is append-only'); END;

-- v0.4: fixed-income fund research. All fund history is append-only. A re-received value that differs from the
-- stored one is never overwritten: it is logged in fund_conflicts (characteristic observations keep both values,
-- keyed by value, and the latest retrieval wins for display).
CREATE TABLE IF NOT EXISTS fund_observations (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    convention TEXT,
    published_label TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    verification_status TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (ticker, field, as_of_date, source, value)
);
CREATE TABLE IF NOT EXISTS fund_breakdowns (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    kind TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    label TEXT NOT NULL,
    weight_pct TEXT NOT NULL,
    source TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    UNIQUE (ticker, kind, as_of_date, label, source)
);
CREATE TABLE IF NOT EXISTS fund_prices (
    ticker TEXT NOT NULL,
    price_type TEXT NOT NULL CHECK (price_type IN ('nav','market_close')),
    source TEXT NOT NULL,
    price_date TEXT NOT NULL,
    value TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    PRIMARY KEY (ticker, price_type, source, price_date)
);
CREATE TABLE IF NOT EXISTS fund_distributions (
    ticker TEXT NOT NULL,
    source TEXT NOT NULL,
    ex_date TEXT NOT NULL,
    record_date TEXT,
    pay_date TEXT,
    total TEXT NOT NULL,
    income TEXT,
    short_term_gain TEXT,
    long_term_gain TEXT,
    return_of_capital TEXT,
    source_reference TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    PRIMARY KEY (ticker, source, ex_date)
);
CREATE TABLE IF NOT EXISTS fund_return_index (
    ticker TEXT NOT NULL,
    basis TEXT NOT NULL,
    source TEXT NOT NULL,
    index_date TEXT NOT NULL,
    value TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    PRIMARY KEY (ticker, basis, source, index_date)
);
CREATE TABLE IF NOT EXISTS fund_conflicts (
    id INTEGER PRIMARY KEY,
    table_name TEXT NOT NULL,
    record_key TEXT NOT NULL,
    stored_value TEXT NOT NULL,
    received_value TEXT NOT NULL,
    source TEXT NOT NULL,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credit_series (
    series_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    provider TEXT NOT NULL,
    label TEXT NOT NULL,
    metric TEXT NOT NULL,
    segment TEXT NOT NULL,
    grade TEXT NOT NULL,
    source_unit TEXT NOT NULL,
    canonical_unit TEXT NOT NULL,
    frequency TEXT NOT NULL,
    source_url TEXT NOT NULL,
    licensing TEXT NOT NULL,
    availability TEXT NOT NULL DEFAULT 'unverified' CHECK (availability IN ('unverified','available','unavailable')),
    availability_checked_at TEXT,
    availability_detail TEXT
);

CREATE TABLE IF NOT EXISTS credit_observations (
    series_id TEXT NOT NULL,
    observation_date TEXT NOT NULL,
    value TEXT,
    canonical_unit TEXT NOT NULL,
    source_value TEXT,
    source_unit TEXT NOT NULL,
    quality_status TEXT NOT NULL CHECK (quality_status IN ('observed','missing')),
    source_reference TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    revised_at TEXT,
    PRIMARY KEY (series_id, observation_date),
    CHECK ((value IS NULL) = (quality_status = 'missing'))
);

CREATE TABLE IF NOT EXISTS credit_revisions (
    id INTEGER PRIMARY KEY,
    series_id TEXT NOT NULL,
    observation_date TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    old_source_value TEXT,
    new_source_value TEXT,
    source_reference TEXT NOT NULL,
    revised_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS credit_revisions_no_update BEFORE UPDATE ON credit_revisions
BEGIN SELECT RAISE(ABORT, 'credit_revisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS credit_revisions_no_delete BEFORE DELETE ON credit_revisions
BEGIN SELECT RAISE(ABORT, 'credit_revisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS credit_observations_no_delete BEFORE DELETE ON credit_observations
BEGIN SELECT RAISE(ABORT, 'credit observations are never deleted (FRED drops old ICE history; we keep it)'); END;

CREATE TRIGGER IF NOT EXISTS fund_observations_no_update BEFORE UPDATE ON fund_observations
BEGIN SELECT RAISE(ABORT, 'fund_observations is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_observations_no_delete BEFORE DELETE ON fund_observations
BEGIN SELECT RAISE(ABORT, 'fund_observations is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_breakdowns_no_update BEFORE UPDATE ON fund_breakdowns
BEGIN SELECT RAISE(ABORT, 'fund_breakdowns is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_breakdowns_no_delete BEFORE DELETE ON fund_breakdowns
BEGIN SELECT RAISE(ABORT, 'fund_breakdowns is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_prices_no_update BEFORE UPDATE ON fund_prices
BEGIN SELECT RAISE(ABORT, 'fund_prices is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_prices_no_delete BEFORE DELETE ON fund_prices
BEGIN SELECT RAISE(ABORT, 'fund_prices is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_distributions_no_update BEFORE UPDATE ON fund_distributions
BEGIN SELECT RAISE(ABORT, 'fund_distributions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_distributions_no_delete BEFORE DELETE ON fund_distributions
BEGIN SELECT RAISE(ABORT, 'fund_distributions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_return_index_no_update BEFORE UPDATE ON fund_return_index
BEGIN SELECT RAISE(ABORT, 'fund_return_index is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_return_index_no_delete BEFORE DELETE ON fund_return_index
BEGIN SELECT RAISE(ABORT, 'fund_return_index is append-only'); END;
CREATE TRIGGER IF NOT EXISTS fund_conflicts_no_update BEFORE UPDATE ON fund_conflicts
BEGIN SELECT RAISE(ABORT, 'fund_conflicts is append-only'); END;
CREATE INDEX IF NOT EXISTS idx_fund_obs ON fund_observations (ticker, field, as_of_date);

CREATE INDEX IF NOT EXISTS idx_obs_series_date ON observations (series_id, observation_date);
CREATE INDEX IF NOT EXISTS idx_obs_source_bench_date
    ON observations (source, category, maturity_months, observation_date);
CREATE INDEX IF NOT EXISTS idx_runs_series ON ingestion_runs (series_id, finished_at);
"""


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


MIGRATIONS = (
    # v0.2: how the rate was obtained. Existing v0.1 rows were copied from providers' public pages.
    ("cash_observations", "verification_status",
     "ALTER TABLE cash_observations ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'published_source'"),
)


def init_db(conn: sqlite3.Connection, specs: Iterable[SeriesSpec] = ALL_SERIES) -> None:
    conn.executescript(SCHEMA)
    for table, column, ddl in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(ddl)
    for s in specs:
        conn.execute(
            """INSERT INTO series (source, series_id, benchmark_id, category, maturity_months, unit,
                   yield_convention, source_url)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT (source, series_id) DO UPDATE SET benchmark_id=excluded.benchmark_id,
                   category=excluded.category, maturity_months=excluded.maturity_months,
                   unit=excluded.unit, yield_convention=excluded.yield_convention,
                   source_url=excluded.source_url""",
            (s.source, s.series_id, s.benchmark_id, s.category, s.maturity_months, s.unit,
             s.yield_convention, s.source_url),
        )
    conn.commit()


def set_availability(conn: sqlite3.Connection, spec: SeriesSpec, availability: str, detail: str,
                     at: datetime) -> None:
    conn.execute(
        """UPDATE series SET availability=?, availability_detail=?, availability_checked_at=?
           WHERE source=? AND series_id=?""",
        (availability, detail, iso(at), spec.source, spec.series_id),
    )


def upsert_observations(conn: sqlite3.Connection, spec: SeriesSpec, rows: Iterable[tuple[date, Decimal | None]],
                        source_reference: str, at: datetime) -> tuple[int, int]:
    """Idempotent insert. Unchanged rows are untouched; changed values are recorded as revisions.

    Returns (inserted, revised).
    """
    inserted = revised = 0
    stamp = iso(at)
    for obs_date, value in rows:
        key = (spec.source, spec.series_id, obs_date.isoformat())
        new_value = None if value is None else format(value, "f")
        existing = conn.execute(
            "SELECT value FROM observations WHERE source=? AND series_id=? AND observation_date=?", key
        ).fetchone()
        status = "missing" if new_value is None else "observed"
        if existing is None:
            conn.execute(
                """INSERT INTO observations (source, series_id, category, maturity_months, observation_date,
                       value, unit, yield_convention, quality_status, source_reference, ingested_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (*key[:2], spec.category, spec.maturity_months, key[2], new_value, spec.unit,
                 spec.yield_convention, status, source_reference, stamp),
            )
            inserted += 1
        elif existing["value"] != new_value and not _same_decimal(existing["value"], new_value):
            conn.execute(
                """INSERT INTO observation_revisions (source, series_id, observation_date, old_value, new_value,
                       source_reference, revised_at) VALUES (?,?,?,?,?,?,?)""",
                (*key, existing["value"], new_value, source_reference, stamp),
            )
            conn.execute(
                """UPDATE observations SET value=?, quality_status=?, source_reference=?, revised_at=?
                   WHERE source=? AND series_id=? AND observation_date=?""",
                (new_value, status, source_reference, stamp, *key),
            )
            revised += 1
    return inserted, revised


def _same_decimal(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    return Decimal(a) == Decimal(b)


def record_run(conn: sqlite3.Connection, **fields) -> None:
    cols = ",".join(fields)
    conn.execute(f"INSERT INTO ingestion_runs ({cols}) VALUES ({','.join('?' * len(fields))})",
                 tuple(fields.values()))


def series_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM series ORDER BY category, maturity_months").fetchall()


def observations_for(conn: sqlite3.Connection, series_id: str, start: date | None = None,
                     end: date | None = None, observed_only: bool = True) -> list[tuple[date, Decimal | None]]:
    sql = "SELECT observation_date, value FROM observations WHERE series_id=?"
    args: list = [series_id]
    if observed_only:
        sql += " AND quality_status='observed'"
    if start:
        sql += " AND observation_date>=?"
        args.append(start.isoformat())
    if end:
        sql += " AND observation_date<=?"
        args.append(end.isoformat())
    sql += " ORDER BY observation_date"
    return [
        (date.fromisoformat(r[0]), None if r[1] is None else Decimal(r[1]))
        for r in conn.execute(sql, args)
    ]


def coverage(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT s.series_id, s.category, s.maturity_months, s.availability, s.availability_detail,
                  MIN(CASE WHEN o.quality_status='observed' THEN o.observation_date END) AS first_observed,
                  MAX(CASE WHEN o.quality_status='observed' THEN o.observation_date END) AS last_observed,
                  SUM(o.quality_status='observed') AS observed_count,
                  SUM(o.quality_status='missing') AS missing_count
           FROM series s LEFT JOIN observations o ON o.series_id = s.series_id AND o.source = s.source
           GROUP BY s.series_id ORDER BY s.category, s.maturity_months"""
    ).fetchall()
    return [dict(r) | {"observed_count": r["observed_count"] or 0, "missing_count": r["missing_count"] or 0}
            for r in rows]


def last_runs(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """Latest ingestion run per series."""
    rows = conn.execute(
        """SELECT r.* FROM ingestion_runs r JOIN (
               SELECT series_id, MAX(id) AS id FROM ingestion_runs GROUP BY series_id) m ON m.id = r.id"""
    ).fetchall()
    return {r["series_id"]: r for r in rows}


def last_successful_ingestion(conn: sqlite3.Connection, source: str | None = None) -> str | None:
    sql, args = "SELECT MAX(finished_at) FROM ingestion_runs WHERE status='success'", []
    if source:
        sql += " AND source=?"
        args.append(source)
    row = conn.execute(sql, args).fetchone()
    return row[0] if row else None
