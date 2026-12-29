"""Fixed-income fund reference data: research universe, characteristic observations and fund history storage.

Rules (v0.4):

* The universe in ``config/funds.toml`` is a research watchlist, never a portfolio or a purchase list.
* Every characteristic is an observation with its own as-of date, source, published label, yield convention and
  verification status. Only the ticker is essential; every other field may be missing, and missing is never zero.
* History is append-only. A value re-received for the same (ticker, field, as-of, source) that differs from the
  stored one is stored alongside it and logged in ``fund_conflicts``; nothing is overwritten.
* Duration is only ever an observed, published figure with its published type. It is never inferred from a fund's
  name or category.
"""

from __future__ import annotations

import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from fixed_income_lab.market import freshness as fr
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.storage.db import iso

# ----------------------------------------------------------------------------------------------- classification

CATEGORIES: dict[str, str] = {
    "treasury_bill": "Treasury bill ETF",
    "floating_rate_treasury": "Floating-rate Treasury ETF",
    "short_treasury": "Short-term Treasury ETF",
    "intermediate_treasury": "Intermediate-term Treasury ETF",
    "long_treasury": "Long-term Treasury ETF",
    "tips": "Inflation-protected Treasury ETF",
    "aggregate": "Aggregate bond ETF",
    "ig_corporate": "Investment-grade corporate bond ETF",
    "high_yield": "High-yield corporate bond ETF",
    "municipal": "Municipal bond ETF",
    "money_market": "Money market fund",
    "equity_reference": "Equity reference (not fixed income)",
}
INSTRUMENT_TYPES = ("etf", "money_market_fund")
TAX_CHARACTERS: dict[str, str] = {
    "treasury_fund": "Treasury fund distributions (state/local exemption only for the disclosed US-obligation share)",
    "government_mmf": "Government money market fund distributions (state/local exemption only for the disclosed "
                      "US-obligation share)",
    "prime_mmf": "Prime money market fund distributions (taxable unless a US-obligation share is configured)",
    "taxable_bond": "Taxable bond fund distributions (corporate / aggregate interest)",
    "municipal_fund": "Municipal fund distributions (exempt shares depend on the fund's disclosure and your state)",
    "equity": "Equity fund distributions (not modeled)",
}
ADAPTERS = ("manual",)  # this distribution has no automated issuer source
VERIFICATION = ("published_source", "issuer_page", "user_reported_unconfirmed", "user_assumption")
CREDIT_CATEGORIES = ("ig_corporate", "high_yield", "aggregate", "municipal")


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    kind: Literal["decimal", "text", "date"]
    unit: str = ""
    convention: str | None = None


def _f(key: str, label: str, kind: Literal["decimal", "text", "date"] = "decimal", unit: str = "",
       convention: str | None = None) -> FieldSpec:
    return FieldSpec(key, label, kind, unit, convention)


FIELDS: dict[str, FieldSpec] = {f.key: f for f in (
    _f("name", "Fund name", "text"),
    _f("benchmark_index", "Benchmark index", "text"),
    _f("inception_date", "Fund inception date", "date"),
    _f("distribution_frequency", "Distribution frequency", "text"),
    _f("cusip", "CUSIP", "text"),
    _f("isin", "ISIN", "text"),
    _f("exchange", "Primary exchange", "text"),
    _f("expense_ratio_pct", "Expense ratio (prospectus)", unit="%"),
    _f("gross_expense_ratio_pct", "Gross expense ratio", unit="%"),
    _f("net_expense_ratio_pct", "Net expense ratio (after waivers)", unit="%"),
    _f("effective_duration_years", "Effective duration", unit="years"),
    _f("option_adjusted_duration_years", "Option-adjusted duration", unit="years"),
    _f("modified_duration_years", "Modified duration", unit="years"),
    _f("weighted_avg_maturity_years", "Weighted average maturity", unit="years"),
    _f("weighted_avg_maturity_days", "Weighted average maturity (money fund WAM)", unit="days"),
    _f("weighted_avg_coupon_pct", "Weighted average coupon", unit="%"),
    _f("convexity", "Convexity (published; scale not documented)"),
    _f("average_credit_quality", "Average credit quality", "text"),
    _f("aum_usd", "Net assets", unit="USD"),
    _f("num_holdings", "Number of holdings"),
    _f("sec_yield_30d_pct", "30-day SEC yield", unit="%", convention=cv.SEC_30DAY),
    _f("sec_yield_30d_unsubsidized_pct", "30-day SEC yield (unsubsidized)", unit="%", convention=cv.SEC_30DAY),
    _f("sec_yield_7d_pct", "7-day SEC yield", unit="%", convention=cv.SEC_7DAY),
    _f("sec_yield_7d_effective_pct", "7-day effective yield", unit="%", convention=cv.SEC_7DAY_EFFECTIVE),
    _f("ttm_distribution_yield_pct", "12-month trailing distribution yield", unit="%",
       convention=cv.TTM_DISTRIBUTION),
    _f("distribution_yield_pct", "Distribution yield (published)", unit="%", convention=cv.DISTRIBUTION_YIELD),
    _f("ytm_pct", "Portfolio average yield to maturity (gross of expenses)", unit="%", convention=cv.PORTFOLIO_YTM),
    _f("ytw_pct", "Portfolio average yield to worst (gross of expenses)", unit="%", convention=cv.PORTFOLIO_YTM),
    _f("real_yield_pct", "Real yield (published)", unit="%"),
    _f("oas_bps", "Option-adjusted spread (published)", unit="bps"),
    _f("nav", "NAV per share", unit="USD"),
    _f("market_price", "Market closing price", unit="USD"),
    _f("premium_discount_pct", "Premium/discount to NAV", unit="%"),
    _f("median_bid_ask_spread_pct", "30-day median bid/ask spread", unit="%"),
    _f("issuer_std_dev_3y_pct", "Standard deviation, 3y (issuer)", unit="%"),
    _f("issuer_tax_equivalent_sec_yield_pct", "Tax-equivalent SEC yield (issuer's assumed tax rate)", unit="%"),
    _f("official_return_1m_pct", "Official NAV total return, 1 month", unit="%"),
    _f("official_return_qtd_pct", "Official NAV total return, QTD", unit="%"),
    _f("official_return_ytd_pct", "Official NAV total return, YTD", unit="%"),
    _f("official_return_1y_pct", "Official NAV total return, 1 year", unit="%"),
    _f("official_return_3y_ann_pct", "Official NAV total return, 3 years annualized", unit="%"),
    _f("official_return_5y_ann_pct", "Official NAV total return, 5 years annualized", unit="%"),
    _f("official_return_10y_ann_pct", "Official NAV total return, 10 years annualized", unit="%"),
    _f("official_return_si_ann_pct", "Official NAV total return, since inception annualized", unit="%"),
)}
DURATION_FIELDS = ("effective_duration_years", "option_adjusted_duration_years", "modified_duration_years")
YIELD_FIELDS = ("sec_yield_30d_pct", "sec_yield_7d_pct", "sec_yield_7d_effective_pct", "ttm_distribution_yield_pct",
                "distribution_yield_pct", "ytm_pct", "ytw_pct")


# ----------------------------------------------------------------------------------------------------- universe

@dataclass(frozen=True)
class FundTaxConfig:
    us_gov_obligations_pct: Decimal | None = None
    federal_exempt_pct: Decimal | None = None
    state_exempt_pct: Decimal | None = None
    tax_year: int | None = None
    source: str = ""
    verification: str = ""
    notes: str = ""


@dataclass(frozen=True)
class FundConfig:
    ticker: str
    name: str
    issuer: str
    instrument_type: str
    category: str
    tax_character: str
    adapter: str
    url: str = ""
    nav_history_url: str = ""
    notes: str = ""
    enabled: bool = True
    tax: FundTaxConfig = field(default_factory=FundTaxConfig)

    @property
    def category_label(self) -> str:
        return CATEGORIES[self.category]

    @property
    def is_money_market(self) -> bool:
        return self.instrument_type == "money_market_fund"

    @property
    def is_fixed_income(self) -> bool:
        return self.category != "equity_reference"


@dataclass(frozen=True)
class ModeledConfig:
    key: str
    label: str
    kind: Literal["bill_accrual", "par_bond_roll"]
    series_id: str
    tenor_years: int | None = None


@dataclass(frozen=True)
class Universe:
    funds: dict[str, FundConfig]
    modeled: tuple[ModeledConfig, ...]

    def enabled(self) -> list[FundConfig]:
        return [f for f in self.funds.values() if f.enabled]


def _dec(v: object) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, float):
        raise ValueError("write decimal values in funds.toml as strings")
    return Decimal(str(v))


def parse_universe(raw: dict) -> Universe:
    funds: dict[str, FundConfig] = {}
    for f in raw.get("fund", []):
        ticker = str(f["ticker"]).strip().upper()
        if not ticker:
            raise ValueError("fund without a ticker")
        if ticker in funds:
            raise ValueError(f"duplicate fund {ticker}")
        cat, itype, tax, adapter = f["category"], f["instrument_type"], f["tax_character"], f["adapter"]
        for value, allowed, what in ((cat, CATEGORIES, "category"), (itype, INSTRUMENT_TYPES, "instrument_type"),
                                     (tax, TAX_CHARACTERS, "tax_character"), (adapter, ADAPTERS, "adapter")):
            if value not in allowed:
                raise ValueError(f"{ticker}: unknown {what} {value!r}")
        t = f.get("tax", {})
        tax_cfg = FundTaxConfig(
            us_gov_obligations_pct=_dec(t.get("us_gov_obligations_pct")),
            federal_exempt_pct=_dec(t.get("federal_exempt_pct")),
            state_exempt_pct=_dec(t.get("state_exempt_pct")),
            tax_year=int(t["tax_year"]) if t.get("tax_year") else None,
            source=str(t.get("source", "")), verification=str(t.get("verification", "")),
            notes=str(t.get("notes", "")))
        for pct in (tax_cfg.us_gov_obligations_pct, tax_cfg.federal_exempt_pct, tax_cfg.state_exempt_pct):
            if pct is not None and not Decimal(0) <= pct <= Decimal(100):
                raise ValueError(f"{ticker}: tax percentages must be between 0 and 100")
        if any(p is not None for p in (tax_cfg.us_gov_obligations_pct, tax_cfg.federal_exempt_pct,
                                       tax_cfg.state_exempt_pct)):
            if tax_cfg.verification not in ("published_source", "user_assumption") or not tax_cfg.source:
                raise ValueError(f"{ticker}: a tax percentage needs a source and verification "
                                 "('published_source' or 'user_assumption')")
        funds[ticker] = FundConfig(
            ticker=ticker, name=str(f["name"]), issuer=str(f["issuer"]), instrument_type=itype, category=cat,
            tax_character=tax, adapter=adapter, url=str(f.get("url", "")),
            nav_history_url=str(f.get("nav_history_url", "")), notes=str(f.get("notes", "")),
            enabled=bool(f.get("enabled", True)), tax=tax_cfg)
    modeled = tuple(ModeledConfig(key=str(m["key"]), label=str(m["label"]), kind=m["kind"],
                                  series_id=str(m["series_id"]),
                                  tenor_years=int(m["tenor_years"]) if m.get("tenor_years") else None)
                    for m in raw.get("modeled", []))
    for m in modeled:
        if m.kind not in ("bill_accrual", "par_bond_roll") or (m.kind == "par_bond_roll" and not m.tenor_years):
            raise ValueError(f"modeled strategy {m.key}: kind must be bill_accrual or par_bond_roll (with tenor)")
    return Universe(funds, modeled)


def load_universe(root: Path, universe_path: str) -> Universe:
    p = Path(universe_path)
    return parse_universe(tomllib.loads((p if p.is_absolute() else root / p).read_text()))


# -------------------------------------------------------------------------------------------- observation input

class ObservationIn(BaseModel):
    """One fund characteristic observation (automated or manual)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    ticker: str
    field: str
    value: str
    as_of_date: date
    source: str
    source_reference: str
    verification_status: str = "published_source"
    published_label: str = ""
    convention: str | None = None
    notes: str = ""

    @field_validator("ticker")
    @classmethod
    def _upper(cls, v: str) -> str:
        if not v:
            raise ValueError("ticker is required")
        return v.upper()

    @field_validator("source_reference")
    @classmethod
    def _ref(cls, v: str) -> str:
        if not v:
            raise ValueError("source reference is required (URL or description of where the value came from)")
        return v

    @model_validator(mode="after")
    def _check(self) -> ObservationIn:
        spec = FIELDS.get(self.field)
        if spec is None:
            raise ValueError(f"unknown field {self.field!r}")
        if self.verification_status not in VERIFICATION:
            raise ValueError(f"verification_status must be one of {VERIFICATION}")
        if spec.kind == "decimal":
            try:
                d = Decimal(self.value.replace(",", "").rstrip("%").strip())
            except InvalidOperation as exc:
                raise ValueError(f"{self.field}: not a number: {self.value!r}") from exc
            if not d.is_finite():
                raise ValueError(f"{self.field}: not finite")
            if spec.unit == "%" and spec.convention and not Decimal(-50) <= d <= Decimal(100):
                raise ValueError(f"{self.field}: {d}% is outside the plausible range")
            self.value = str(d)
        elif spec.kind == "date":
            self.value = date.fromisoformat(self.value).isoformat()
        elif not self.value:
            raise ValueError(f"{self.field}: empty value")
        if spec.convention and self.convention is None:
            self.convention = spec.convention
        if self.convention is not None and self.convention not in cv.CONVENTIONS:
            raise ValueError(f"unknown yield convention {self.convention!r}")
        return self


@dataclass(frozen=True)
class DistributionRow:
    ex_date: date
    total: Decimal
    record_date: date | None = None
    pay_date: date | None = None
    income: Decimal | None = None
    short_term_gain: Decimal | None = None
    long_term_gain: Decimal | None = None
    return_of_capital: Decimal | None = None


@dataclass
class FundSnapshot:
    """Everything one source request yielded for one fund."""

    ticker: str
    source: str
    source_reference: str
    observations: list[ObservationIn] = field(default_factory=list)
    breakdowns: list[tuple[str, date, str, Decimal]] = field(default_factory=list)  # kind, as_of, label, weight
    distributions: list[DistributionRow] = field(default_factory=list)
    return_index: list[tuple[date, Decimal]] = field(default_factory=list)
    return_index_basis: str = ""
    prices: list[tuple[date, Decimal]] = field(default_factory=list)
    price_type: str = "nav"
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------------- storage

@dataclass
class StoreCounts:
    new: int = 0
    unchanged: int = 0
    conflicts: int = 0

    def add(self, outcome: str) -> None:
        setattr(self, outcome, getattr(self, outcome) + 1)

    def __str__(self) -> str:
        return f"new={self.new} unchanged={self.unchanged} conflicts={self.conflicts}"


def _same(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return a == b


def _conflict(conn: sqlite3.Connection, table: str, key: str, stored: str, received: str, source: str,
              at: datetime) -> None:
    conn.execute("INSERT INTO fund_conflicts (table_name, record_key, stored_value, received_value, source, seen_at)"
                 " VALUES (?,?,?,?,?,?)", (table, key, stored, received, source, iso(at)))


def record_observation(conn: sqlite3.Connection, o: ObservationIn, at: datetime) -> str:
    rows = conn.execute("SELECT value FROM fund_observations WHERE ticker=? AND field=? AND as_of_date=? AND source=?",
                        (o.ticker, o.field, o.as_of_date.isoformat(), o.source)).fetchall()
    if any(_same(r["value"], o.value) for r in rows):
        return "unchanged"
    conn.execute(
        """INSERT INTO fund_observations (ticker, field, value, as_of_date, convention, published_label, source,
               source_reference, verification_status, retrieved_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (o.ticker, o.field, o.value, o.as_of_date.isoformat(), o.convention, o.published_label, o.source,
         o.source_reference, o.verification_status, iso(at), o.notes))
    if rows:
        _conflict(conn, "fund_observations", f"{o.ticker}/{o.field}/{o.as_of_date}", rows[-1]["value"], o.value,
                  o.source, at)
        return "conflicts"
    return "new"


def _keyed_insert(conn: sqlite3.Connection, table: str, key: dict[str, str], value_col: str, value: str,
                  extra: dict[str, str | None], source: str, at: datetime) -> str:
    where = " AND ".join(f"{k}=?" for k in key)
    row = conn.execute(f"SELECT {value_col} FROM {table} WHERE {where}", tuple(key.values())).fetchone()
    if row is not None:
        if _same(row[0], value):
            return "unchanged"
        _conflict(conn, table, "/".join(key.values()), row[0], value, source, at)
        return "conflicts"
    cols = {**key, value_col: value, **extra}
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                 tuple(cols.values()))
    return "new"


def store_snapshot(conn: sqlite3.Connection, snap: FundSnapshot, at: datetime) -> dict[str, StoreCounts]:
    out = {k: StoreCounts() for k in ("observations", "breakdowns", "distributions", "return_index", "prices")}
    ref, src, t = snap.source_reference, snap.source, snap.ticker
    for o in snap.observations:
        out["observations"].add(record_observation(conn, o, at))
    for kind, as_of, label, weight in snap.breakdowns:
        out["breakdowns"].add(_keyed_insert(
            conn, "fund_breakdowns", {"ticker": t, "kind": kind, "as_of_date": as_of.isoformat(), "label": label,
                                      "source": src},
            "weight_pct", str(weight), {"source_reference": ref, "retrieved_at": iso(at)}, src, at))
    for d in snap.distributions:
        def s(v: object) -> str | None:
            return None if v is None else str(v)
        out["distributions"].add(_keyed_insert(
            conn, "fund_distributions", {"ticker": t, "source": src, "ex_date": d.ex_date.isoformat()}, "total",
            str(d.total), {"record_date": s(d.record_date), "pay_date": s(d.pay_date), "income": s(d.income),
                           "short_term_gain": s(d.short_term_gain), "long_term_gain": s(d.long_term_gain),
                           "return_of_capital": s(d.return_of_capital), "source_reference": ref,
                           "retrieved_at": iso(at)}, src, at))
    for d, v in snap.return_index:
        out["return_index"].add(_keyed_insert(
            conn, "fund_return_index", {"ticker": t, "basis": snap.return_index_basis, "source": src,
                                        "index_date": d.isoformat()},
            "value", str(v), {"source_reference": ref, "retrieved_at": iso(at)}, src, at))
    for d, v in snap.prices:
        out["prices"].add(_keyed_insert(
            conn, "fund_prices", {"ticker": t, "price_type": snap.price_type, "source": src,
                                  "price_date": d.isoformat()},
            "value", str(v), {"source_reference": ref, "retrieved_at": iso(at)}, src, at))
    conn.commit()
    return out


# ----------------------------------------------------------------------------------------------------- queries

@dataclass(frozen=True)
class Obs:
    ticker: str
    field: str
    value: str
    as_of: date
    convention: str | None
    label: str
    source: str
    source_reference: str
    verification: str
    retrieved_at: str
    notes: str

    @property
    def spec(self) -> FieldSpec:
        return FIELDS[self.field]

    @property
    def decimal(self) -> Decimal | None:
        return Decimal(self.value) if self.spec.kind == "decimal" else None


def _obs(r: sqlite3.Row) -> Obs:
    return Obs(r["ticker"], r["field"], r["value"], date.fromisoformat(r["as_of_date"]), r["convention"],
               r["published_label"], r["source"], r["source_reference"], r["verification_status"],
               r["retrieved_at"], r["notes"])


def latest_observations(conn: sqlite3.Connection, ticker: str) -> dict[str, Obs]:
    """Latest observation per field: newest as-of date, then the most recent retrieval."""
    out: dict[str, Obs] = {}
    for r in conn.execute("SELECT * FROM fund_observations WHERE ticker=? ORDER BY as_of_date, retrieved_at, id",
                          (ticker,)):
        out[r["field"]] = _obs(r)
    return out


def observation_history(conn: sqlite3.Connection, ticker: str, field_key: str) -> list[Obs]:
    """One observation per as-of date (the latest retrieval for that date), oldest first."""
    by_date: dict[date, Obs] = {}
    for r in conn.execute("SELECT * FROM fund_observations WHERE ticker=? AND field=? "
                          "ORDER BY as_of_date, retrieved_at, id", (ticker, field_key)):
        o = _obs(r)
        by_date[o.as_of] = o
    return list(by_date.values())


def latest_breakdown(conn: sqlite3.Connection, ticker: str, kind: str) -> tuple[date | None, list[tuple[str, Decimal]],
                                                                              str]:
    row = conn.execute("SELECT MAX(as_of_date) FROM fund_breakdowns WHERE ticker=? AND kind=?",
                       (ticker, kind)).fetchone()
    if row[0] is None:
        return None, [], ""
    rows = conn.execute("SELECT label, weight_pct, source_reference FROM fund_breakdowns WHERE ticker=? AND kind=? "
                        "AND as_of_date=? ORDER BY id", (ticker, kind, row[0])).fetchall()
    return date.fromisoformat(row[0]), [(r[0], Decimal(r[1])) for r in rows], rows[0][2]


@dataclass(frozen=True)
class StoredSeries:
    points: list[tuple[date, Decimal]]
    basis: str
    source: str
    source_reference: str


def return_index(conn: sqlite3.Connection, ticker: str) -> StoredSeries | None:
    row = conn.execute("SELECT basis, source, MAX(source_reference) FROM fund_return_index WHERE ticker=? "
                       "GROUP BY basis, source ORDER BY COUNT(*) DESC LIMIT 1", (ticker,)).fetchone()
    if row is None:
        return None
    pts = [(date.fromisoformat(r[0]), Decimal(r[1])) for r in conn.execute(
        "SELECT index_date, value FROM fund_return_index WHERE ticker=? AND basis=? AND source=? ORDER BY index_date",
        (ticker, row[0], row[1]))]
    return StoredSeries(pts, row[0], row[1], row[2])


def prices(conn: sqlite3.Connection, ticker: str, price_type: str = "nav") -> StoredSeries | None:
    row = conn.execute("SELECT source, MAX(source_reference) FROM fund_prices WHERE ticker=? AND price_type=? "
                       "GROUP BY source ORDER BY COUNT(*) DESC LIMIT 1", (ticker, price_type)).fetchone()
    if row is None:
        return None
    pts = [(date.fromisoformat(r[0]), Decimal(r[1])) for r in conn.execute(
        "SELECT price_date, value FROM fund_prices WHERE ticker=? AND price_type=? AND source=? ORDER BY price_date",
        (ticker, price_type, row[0]))]
    return StoredSeries(pts, price_type, row[0], row[1])


def distributions(conn: sqlite3.Connection, ticker: str) -> list[DistributionRow]:
    row = conn.execute("SELECT source FROM fund_distributions WHERE ticker=? GROUP BY source ORDER BY COUNT(*) DESC "
                       "LIMIT 1", (ticker,)).fetchone()
    if row is None:
        return []

    def d(v: str | None) -> Decimal | None:
        return None if v is None else Decimal(v)

    return [DistributionRow(date.fromisoformat(r["ex_date"]), Decimal(r["total"]),
                            date.fromisoformat(r["record_date"]) if r["record_date"] else None,
                            date.fromisoformat(r["pay_date"]) if r["pay_date"] else None,
                            d(r["income"]), d(r["short_term_gain"]), d(r["long_term_gain"]), d(r["return_of_capital"]))
            for r in conn.execute("SELECT * FROM fund_distributions WHERE ticker=? AND source=? ORDER BY ex_date",
                                  (ticker, row[0]))]


def conflict_count(conn: sqlite3.Connection, ticker: str | None = None) -> int:
    if ticker is None:
        return conn.execute("SELECT COUNT(*) FROM fund_conflicts").fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM fund_conflicts WHERE record_key LIKE ?", (f"{ticker}/%",)).fetchone()[0]


# ------------------------------------------------------------------------------------------- freshness, quality

def duration_observation(obs: dict[str, Obs]) -> Obs | None:
    """The published duration, by preference effective > option-adjusted > modified. Never inferred."""
    for k in DURATION_FIELDS:
        if k in obs:
            return obs[k]
    return None


def primary_yield(fund: FundConfig, obs: dict[str, Obs]) -> Obs | None:
    """The standardized yield for income comparisons: 7-day SEC for money funds, 30-day SEC otherwise."""
    order = (("sec_yield_7d_pct", "sec_yield_7d_effective_pct") if fund.is_money_market
             else ("sec_yield_30d_pct",))
    for k in order:
        if k in obs:
            return obs[k]
    return None


def age_freshness(observed: date, today: date, limit_days: int, what: str) -> fr.Freshness:
    age = (today - observed).days
    return fr.Freshness(fr.CURRENT if age <= limit_days else fr.STALE, observed, None,
                        f"{what} as of {observed.isoformat()} ({age} day(s) old, limit {limit_days})")


@dataclass(frozen=True)
class FundQuality:
    characteristics: fr.Freshness | None  # latest standardized yield / duration observation
    history: fr.Freshness | None
    history_kind: str  # issuer total-return index | NAV price history | none
    missing: tuple[str, ...]
    conflicts: int


def fund_quality(conn: sqlite3.Connection, fund: FundConfig, obs: dict[str, Obs], today: date,
                 characteristics_stale_days: int, price_stale_bdays: int) -> FundQuality:
    latest_char = max((o.as_of for k, o in obs.items() if k in YIELD_FIELDS + DURATION_FIELDS), default=None)
    char = (age_freshness(latest_char, today, characteristics_stale_days, "latest yield/duration")
            if latest_char else None)
    idx, px = return_index(conn, fund.ticker), prices(conn, fund.ticker)
    hist, kind = None, "none"
    if idx and idx.points:
        last = idx.points[-1][0]
        monthly = len(idx.points) > 1 and (idx.points[-1][0] - idx.points[-2][0]).days > 7
        hist = (age_freshness(last, today, 45, "month-end return index") if monthly
                else fr.market_freshness(last, today, price_stale_bdays))
        kind = "issuer total-return index (" + ("month-end" if monthly else "daily") + ")"
    elif px and px.points:
        hist, kind = fr.market_freshness(px.points[-1][0], today, price_stale_bdays), "NAV price history (daily)"
    missing = []
    if primary_yield(fund, obs) is None and fund.is_fixed_income:
        missing.append("standardized yield")
    if "expense_ratio_pct" not in obs and "net_expense_ratio_pct" not in obs:
        missing.append("expense ratio")
    if fund.is_fixed_income and not fund.is_money_market and duration_observation(obs) is None:
        missing.append("duration")
    if fund.is_money_market and "weighted_avg_maturity_days" not in obs:
        missing.append("WAM")
    if fund.category in CREDIT_CATEGORIES and latest_breakdown(conn, fund.ticker, "credit_quality")[0] is None:
        missing.append("credit quality")
    if kind == "none":
        missing.append("performance history")
    return FundQuality(char, hist, kind, tuple(missing), conflict_count(conn, fund.ticker))
