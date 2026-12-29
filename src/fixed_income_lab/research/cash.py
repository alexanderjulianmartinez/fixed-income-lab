"""Manually entered cash alternatives and the Cash Desk comparison.

- Cash observations and balances are append-only: a new rate or balance is a new row; history is never
  overwritten.
- A manually entered rate is the user's record of a quoted rate, not a verified current offer. Its
  `verification_status` says how it was obtained.
- Each product has a role: an actual personal holding, an external comparison, or an acceptance-test
  entry. Government yield benchmarks are a separate row kind and are never products.
- Hypothetical capital (what-if amount) is independent of recorded balances.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from fixed_income_lab.config import TaxProfile
from fixed_income_lab.decimals import BPS_PER_PERCENT
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import MarketSnapshot
from fixed_income_lab.market.series import SOURCE_LABELS
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import taxes as tx
from fixed_income_lab.storage import db

CATEGORIES = {
    "high_yield_savings": "High-yield savings account",
    "bank_savings": "Bank savings account",
    "cash_sweep": "Brokerage cash sweep (deposits at program banks)",
    "government_mmf": "Government money market fund",
    "treasury_mmf": "Treasury money market fund",
    "other_mmf": "Other money market fund",
}
DEPOSIT_CATEGORIES = ("high_yield_savings", "bank_savings", "cash_sweep")
BANK_CATEGORIES = DEPOSIT_CATEGORIES  # v0.1 name
INSURANCE = {
    "fdic_insured": "FDIC-insured deposit (within limits)",
    "fdic_pass_through": "FDIC pass-through insurance via program banks (verify program limits)",
    "ncua_insured": "NCUA-insured deposit (within limits)",
    "not_insured": "Not deposit-insured",
    "unknown": "Insurance status unknown",
}
ROLES = {
    "personal_holding": "Actual personal cash product",
    "external_comparison": "External comparison product",
    "acceptance_test": "Acceptance-test entry",
}
VERIFICATION = {
    "published_source": "Copied from the provider's published page (URL recorded)",
    "user_confirmed": "Confirmed by the user from their own account",
    "user_reported_unconfirmed": "Reported by the user; not confirmed as current",
    "acceptance_test": "Acceptance-test entry",
}

Category = Literal["high_yield_savings", "bank_savings", "cash_sweep", "government_mmf", "treasury_mmf", "other_mmf"]
Treatment = Literal["taxable", "exempt", "partial", "unknown"]
Basis = Literal["verified", "user_assumption", "simplified_estimate", "unknown"]
Insurance = Literal["fdic_insured", "fdic_pass_through", "ncua_insured", "not_insured", "unknown"]
Role = Literal["personal_holding", "external_comparison", "acceptance_test"]
Verification = Literal["published_source", "user_confirmed", "user_reported_unconfirmed", "acceptance_test"]


def _no_float(v):
    if isinstance(v, float):
        raise ValueError("pass decimal values as strings, not floats")
    if isinstance(v, str) and not v.strip():
        return None
    return v


class CashObservationIn(BaseModel):
    """Validated input for a manually entered cash rate. Rates are percent."""

    provider: str = Field(min_length=1)
    product_name: str = Field(min_length=1)
    category: Category
    published_yield: Decimal = Field(ge=Decimal("-5"), le=Decimal("50"))
    yield_convention: str
    observation_date: date
    source_reference: str = Field(min_length=1, description="URL or manual reference")
    verification_status: Verification = "published_source"
    expense_treatment: str = "unknown"
    federal_tax_treatment: Treatment = "taxable"
    state_tax_treatment: Treatment | None = None
    local_tax_treatment: Treatment | None = None
    state_taxable_fraction: Decimal | None = Field(default=None, ge=0, le=1)
    local_taxable_fraction: Decimal | None = Field(default=None, ge=0, le=1)
    tax_treatment_basis: Basis | None = None
    deposit_insurance: Insurance | None = None
    liquidity: str | None = None
    minimum_balance_usd: Decimal | None = Field(default=None, ge=0)
    notes: str = ""

    _floats = field_validator("published_yield", "state_taxable_fraction", "local_taxable_fraction",
                              "minimum_balance_usd", mode="before")(classmethod(lambda cls, v: _no_float(v)))

    @field_validator("yield_convention")
    @classmethod
    def _convention(cls, v: str) -> str:
        if v not in cv.CASH_INPUT_CONVENTIONS:
            raise ValueError(f"yield_convention must be one of {', '.join(cv.CASH_INPUT_CONVENTIONS)}")
        return v

    @model_validator(mode="after")
    def _defaults(self) -> CashObservationIn:
        deposit = self.category in DEPOSIT_CATEGORIES
        # Bank deposit interest is taxable everywhere. Fund state/local treatment depends on holdings and
        # the jurisdiction's rules, so it stays unknown unless the user says otherwise.
        default_level = "taxable" if deposit else "unknown"
        if self.state_tax_treatment is None:
            self.state_tax_treatment = default_level
        if self.local_tax_treatment is None:
            self.local_tax_treatment = default_level
        if self.tax_treatment_basis is None:
            if deposit and self.state_tax_treatment == self.local_tax_treatment == "taxable":
                self.tax_treatment_basis = "verified"
            elif "unknown" in (self.state_tax_treatment, self.local_tax_treatment):
                self.tax_treatment_basis = "unknown"
            else:
                self.tax_treatment_basis = "user_assumption"
        if self.deposit_insurance is None:
            self.deposit_insurance = "unknown" if deposit else "not_insured"
        if not deposit and self.deposit_insurance in ("fdic_insured", "fdic_pass_through", "ncua_insured"):
            raise ValueError("money market funds are not FDIC/NCUA-insured deposits")
        if self.liquidity is None:
            self.liquidity = {
                "cash_sweep": "Brokerage cash account; withdrawals typically settle in 1–2 business days (verify)",
            }.get(self.category, "Typically same/next-business-day withdrawal; bank may limit transfers" if deposit
                  else "Typically T+0/T+1 redemption at ~$1.00 NAV; fees/gates possible under stress")
        if self.expense_treatment == "unknown" and self.yield_convention in (cv.SEC_7DAY, cv.SEC_7DAY_EFFECTIVE):
            self.expense_treatment = "net of fund expenses (SEC yield definition)"
        for level, frac in ((self.state_tax_treatment, self.state_taxable_fraction),
                            (self.local_tax_treatment, self.local_taxable_fraction)):
            if level == "partial" and frac is None:
                raise ValueError("partial state/local treatment needs a taxable fraction (0-1)")
        if self.observation_date > date.today():
            raise ValueError("observation_date cannot be in the future")
        return self


class BalanceIn(BaseModel):
    provider: str = Field(min_length=1)
    product_name: str = Field(min_length=1)
    balance_usd: Decimal = Field(ge=0)
    as_of_date: date
    source_reference: str = "manual entry"

    _floats = field_validator("balance_usd", mode="before")(classmethod(lambda cls, v: _no_float(v)))

    @model_validator(mode="after")
    def _not_future(self) -> BalanceIn:
        if self.as_of_date > date.today():
            raise ValueError("as_of_date cannot be in the future")
        return self


def _s(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")


def add_observation(conn: sqlite3.Connection, obs: CashObservationIn) -> int:
    cur = conn.execute(
        """INSERT INTO cash_observations (provider, product_name, category, published_yield, yield_convention,
               observation_date, source_reference, expense_treatment, federal_tax_treatment, state_tax_treatment,
               local_tax_treatment, state_taxable_fraction, local_taxable_fraction, tax_treatment_basis,
               deposit_insurance, liquidity, minimum_balance_usd, notes, entered_at, verification_status)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (obs.provider.strip(), obs.product_name.strip(), obs.category, _s(obs.published_yield),
         obs.yield_convention, obs.observation_date.isoformat(), obs.source_reference.strip(),
         obs.expense_treatment, obs.federal_tax_treatment, obs.state_tax_treatment, obs.local_tax_treatment,
         _s(obs.state_taxable_fraction), _s(obs.local_taxable_fraction), obs.tax_treatment_basis,
         obs.deposit_insurance, obs.liquidity, _s(obs.minimum_balance_usd), obs.notes, db.iso(db.utcnow()),
         obs.verification_status),
    )
    conn.commit()
    return int(cur.lastrowid)


def set_product(conn: sqlite3.Connection, provider: str, product_name: str, role: str | None = None,
                liquidity_requirement: str | None = None, notes: str | None = None) -> None:
    """Create or update product metadata (role, personal liquidity requirement). Metadata, not history."""
    if role is not None and role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    existing = conn.execute("SELECT * FROM cash_products WHERE provider=? AND product_name=?",
                            (provider, product_name)).fetchone()
    values = {
        "role": role or (existing["role"] if existing else "external_comparison"),
        "liquidity_requirement": liquidity_requirement if liquidity_requirement is not None
        else (existing["liquidity_requirement"] if existing else ""),
        "notes": notes if notes is not None else (existing["notes"] if existing else ""),
    }
    conn.execute(
        """INSERT INTO cash_products (provider, product_name, role, liquidity_requirement, notes, updated_at)
           VALUES (?,?,?,?,?,?) ON CONFLICT (provider, product_name) DO UPDATE SET role=excluded.role,
           liquidity_requirement=excluded.liquidity_requirement, notes=excluded.notes,
           updated_at=excluded.updated_at""",
        (provider, product_name, values["role"], values["liquidity_requirement"], values["notes"],
         db.iso(db.utcnow())))
    conn.commit()


def add_balance(conn: sqlite3.Connection, bal: BalanceIn) -> int:
    cur = conn.execute(
        """INSERT INTO cash_balances (provider, product_name, balance_usd, as_of_date, source_reference, entered_at)
           VALUES (?,?,?,?,?,?)""",
        (bal.provider.strip(), bal.product_name.strip(), _s(bal.balance_usd), bal.as_of_date.isoformat(),
         bal.source_reference, db.iso(db.utcnow())))
    conn.commit()
    return int(cur.lastrowid)


def products(conn: sqlite3.Connection) -> dict[tuple[str, str], sqlite3.Row]:
    return {(r["provider"], r["product_name"]): r for r in conn.execute("SELECT * FROM cash_products")}


def latest_balances(conn: sqlite3.Connection) -> dict[tuple[str, str], sqlite3.Row]:
    rows = conn.execute(
        """SELECT b.* FROM cash_balances b WHERE b.id = (
               SELECT b2.id FROM cash_balances b2 WHERE b2.provider=b.provider AND b2.product_name=b.product_name
               ORDER BY b2.as_of_date DESC, b2.id DESC LIMIT 1)""").fetchall()
    return {(r["provider"], r["product_name"]): r for r in rows}


def all_balances(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM cash_balances ORDER BY as_of_date DESC, id DESC").fetchall()


def all_observations(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM cash_observations ORDER BY provider, product_name, observation_date DESC, id DESC"
    ).fetchall()


def latest_by_product(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT c.* FROM cash_observations c
           WHERE c.id = (SELECT c2.id FROM cash_observations c2
                         WHERE c2.provider = c.provider AND c2.product_name = c.product_name
                         ORDER BY c2.observation_date DESC, c2.id DESC LIMIT 1)
           ORDER BY c.provider, c.product_name"""
    ).fetchall()


def treatment_from_row(r: sqlite3.Row) -> tx.TaxTreatment:
    dec = lambda v: None if v is None else Decimal(v)  # noqa: E731
    return tx.TaxTreatment(r["federal_tax_treatment"], r["state_tax_treatment"], r["local_tax_treatment"],
                           dec(r["state_taxable_fraction"]), dec(r["local_taxable_fraction"]),
                           r["tax_treatment_basis"])


def _pct(v: Decimal | None, places: int = 4) -> str:
    return "—" if v is None else f"{v.quantize(Decimal(1).scaleb(-places))}%"


@dataclass
class ComparisonRow:
    kind: str  # market_benchmark | cash_product
    name: str
    provider: str | None
    category: str
    published_yield: Decimal | None
    yield_convention: str
    comparable: cv.Normalized
    effective_tax_rate: Decimal | None
    tax_treatment: tx.TaxTreatment
    unknown_tax_levels: tuple[str, ...]
    after_tax_yield: Decimal | None
    annual_income: Decimal | None  # on the hypothetical capital
    liquidity: str
    risk: str
    observation_date: date | None
    freshness: fr.Freshness
    source_reference: str | None
    eligible: bool = False
    ineligible_reasons: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    advantage_vs_primary_bps: Decimal | None = None  # this row's after-tax minus primary benchmark's
    break_even_vs_primary: Decimal | None = None  # comparable yield this row needs to match primary benchmark
    observation_id: int | None = None
    notes: str = ""
    role: str = "external_comparison"  # products only
    verification_status: str = "published_source"
    source: str | None = None  # benchmark rows: data source of the preferred series
    series_id: str | None = None
    benchmark_id: str | None = None
    tax_rate_formula: str = ""
    after_tax_formula: str = ""
    quoted_basis_after_tax: Decimal | None = None  # published yield × (1 − rate), no normalization
    balance_usd: Decimal | None = None
    balance_as_of: date | None = None
    income_on_balance: Decimal | None = None
    liquidity_requirement: str = ""

    @property
    def is_personal(self) -> bool:
        return self.kind == "cash_product" and self.role == "personal_holding"


@dataclass
class CashDesk:
    capital_usd: Decimal  # hypothetical capital, independent of recorded balances
    tax_profile: TaxProfile
    primary_benchmark: ComparisonRow | None
    benchmarks: list[ComparisonRow]
    products: list[ComparisonRow]  # eligible first (by after-tax yield), then ineligible
    tax_equivalent_yield_of_primary: Decimal | None  # fully-taxable yield matching primary after tax
    fully_taxable_rate: Decimal

    @property
    def rows(self) -> list[ComparisonRow]:
        return self.benchmarks + self.products

    @property
    def personal(self) -> list[ComparisonRow]:
        return [p for p in self.products if p.role == "personal_holding"]

    @property
    def comparisons(self) -> list[ComparisonRow]:
        return [p for p in self.products if p.role != "personal_holding"]

    @property
    def recorded_personal_balance(self) -> Decimal | None:
        vals = [p.balance_usd for p in self.personal if p.balance_usd is not None]
        return sum(vals, Decimal(0)) if vals else None


def _risk_for(category: str, insurance: str) -> str:
    if category in DEPOSIT_CATEGORIES:
        ins = INSURANCE.get(insurance, insurance)
        extra = (" Sweep programs spread deposits across program banks; coverage depends on the program and on "
                 "other deposits you hold at those banks." if category == "cash_sweep" else
                 " FDIC coverage is per depositor, per insured bank, per ownership category (standard $250,000).")
        return f"Bank deposit — {ins}.{extra} Verify the insured status."
    return ("Money market fund — NOT a bank deposit, NOT FDIC-insured, not guaranteed; can lose value. "
            "SIPC covers broker failure, not investment loss.")


def _tax_parts(profile: TaxProfile, treatment: tx.TaxTreatment, comp: cv.Normalized,
               published: Decimal | None) -> tuple[tx.Fractions, Decimal, Decimal | None, str, str, Decimal | None]:
    f = tx.fractions_for(treatment, profile)
    rate = tx.effective_tax_rate(profile, f)
    at = tx.after_tax_yield(comp.value, rate) if comp.value is not None else None
    rate_formula = tx.rate_formula(profile, f)
    at_formula = (f"{_pct(comp.value)} × (1 − {_pct(rate, 3)}) = {_pct(at)}" if at is not None
                  else "not computed: yield not comparable")
    quoted = tx.after_tax_yield(published, rate) if published is not None else None
    return f, rate, at, rate_formula, at_formula, quoted


def build_cash_desk(conn: sqlite3.Connection, snapshot: MarketSnapshot, profile: TaxProfile,
                    capital: Decimal, benchmark_ids: tuple[str, ...], primary_benchmark: str,
                    cash_stale_after_days: int) -> CashDesk:
    benchmarks: list[ComparisonRow] = []
    for bid in benchmark_ids:
        b = snapshot.benchmarks.get(bid)
        if b is None:
            continue
        comp = (cv.normalize(b.value, cv.CMT_PAR, b.spec.maturity_months) if b.value is not None
                else cv.Normalized(None, cv.UNSUPPORTED, "no observation", "no observation"))
        _, rate, at, rate_formula, at_formula, quoted = _tax_parts(profile, tx.DIRECT_TREASURY, comp, b.value)
        row = ComparisonRow(
            kind="market_benchmark", name=f"{b.spec.tenor_label} Treasury par yield",
            provider=SOURCE_LABELS.get(b.source, b.source), category="treasury_par_yield_benchmark",
            published_yield=b.value, yield_convention=cv.CMT_PAR, comparable=comp, effective_tax_rate=rate,
            tax_treatment=tx.DIRECT_TREASURY, unknown_tax_levels=(), after_tax_yield=at,
            annual_income=tx.annual_income(capital, at) if at is not None else None,
            liquidity="Benchmark only. Actual bills: TreasuryDirect (hold to maturity) or brokerage (sellable "
                      "before maturity at market price); settlement T+1.",
            risk="Market benchmark, NOT an executable quote. Direct Treasuries carry US government credit; "
                 "price changes if sold before maturity.",
            observation_date=b.observation_date, freshness=b.freshness, source_reference=b.spec.source_url,
            notes=tx.DIRECT_TREASURY.note, source=b.source, series_id=b.spec.series_id, benchmark_id=bid,
            tax_rate_formula=rate_formula, after_tax_formula=at_formula, quoted_basis_after_tax=quoted,
        )
        row.caveats.append(comp.note)
        if b.freshness.status != fr.CURRENT:
            row.ineligible_reasons.append(f"benchmark {b.freshness.status}")
        row.eligible = not row.ineligible_reasons and at is not None
        benchmarks.append(row)

    primary = next((r for r in benchmarks if r.benchmark_id == primary_benchmark), None)
    full_rate = tx.fully_taxable_rate(profile)
    tey = (tx.yield_needed(primary.after_tax_yield, full_rate)
           if primary and primary.after_tax_yield is not None else None)

    meta = products(conn)
    balances = latest_balances(conn)
    today = snapshot.today
    rows: list[ComparisonRow] = []
    for r in latest_by_product(conn):
        key = (r["provider"], r["product_name"])
        pm = meta.get(key)
        role = pm["role"] if pm else "external_comparison"
        treatment = treatment_from_row(r)
        comp = cv.normalize(Decimal(r["published_yield"]), r["yield_convention"])
        f, rate, at, rate_formula, at_formula, _ = _tax_parts(profile, treatment, comp, Decimal(r["published_yield"]))
        fresh = fr.cash_freshness(date.fromisoformat(r["observation_date"]), today, cash_stale_after_days)
        bal = balances.get(key)
        balance = Decimal(bal["balance_usd"]) if bal else None
        row = ComparisonRow(
            kind="cash_product", name=r["product_name"], provider=r["provider"], category=r["category"],
            published_yield=Decimal(r["published_yield"]), yield_convention=r["yield_convention"],
            comparable=comp, effective_tax_rate=rate, tax_treatment=treatment, unknown_tax_levels=f.unknown_levels,
            after_tax_yield=at, annual_income=tx.annual_income(capital, at) if at is not None else None,
            liquidity=r["liquidity"], risk=_risk_for(r["category"], r["deposit_insurance"]),
            observation_date=date.fromisoformat(r["observation_date"]), freshness=fresh,
            source_reference=r["source_reference"], observation_id=r["id"], notes=r["notes"],
            role=role, verification_status=r["verification_status"], tax_rate_formula=rate_formula,
            after_tax_formula=at_formula, balance_usd=balance,
            balance_as_of=date.fromisoformat(bal["as_of_date"]) if bal else None,
            income_on_balance=tx.annual_income(balance, at) if (balance is not None and at is not None) else None,
            liquidity_requirement=pm["liquidity_requirement"] if pm else "",
        )
        if role == "acceptance_test" or r["verification_status"] == "acceptance_test":
            row.ineligible_reasons.append("acceptance-test entry, not a real offer")
        if r["verification_status"] == "user_reported_unconfirmed":
            row.ineligible_reasons.append("unconfirmed user-reported rate — confirm it in your account and record "
                                          "it as user_confirmed")
        if fresh.status != fr.CURRENT:
            row.ineligible_reasons.append("stale manual rate — re-verify and enter a new observation")
        if comp.value is None:
            row.ineligible_reasons.append(f"yield not comparable: {comp.note}")
        if comp.comparability == cv.ESTIMATE:
            row.caveats.append(f"comparable yield is an annualized estimate: {comp.note}")
        if f.unknown_levels:
            row.caveats.append(f"{'/'.join(f.unknown_levels)} tax treatment unknown — computed as fully taxable "
                               "(conservative lower bound on after-tax yield)")
        if role == "personal_holding" and balance is None:
            row.caveats.append("no balance recorded — income on actual balance not computed")
        if primary and primary.after_tax_yield is not None and at is not None:
            row.advantage_vs_primary_bps = (at - primary.after_tax_yield) * BPS_PER_PERCENT
            row.break_even_vs_primary = tx.yield_needed(primary.after_tax_yield, rate)
        row.eligible = not row.ineligible_reasons
        rows.append(row)
    rows.sort(key=lambda r: (r.role != "personal_holding", not r.eligible, -(r.after_tax_yield or Decimal("-999"))))
    return CashDesk(capital, profile, primary, benchmarks, rows, tey, full_rate)
