"""fixed-income-lab command line interface."""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import typer
from pydantic import ValidationError

from fixed_income_lab.config import load_settings
from fixed_income_lab.decimals import fmt
from fixed_income_lab.market.ingest import IngestSummary, ingest
from fixed_income_lab.research import cash as cash_mod
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.sources.fred import FredClient
from fixed_income_lab.sources.treasury import TreasuryClient
from fixed_income_lab.storage import db

app = typer.Typer(help="Fixed Income Lab — local fixed-income research toolkit (research only, no transactions).",
                  no_args_is_help=True)
cash_app = typer.Typer(help="Manually entered cash alternative rates (append-only).", no_args_is_help=True)
schedule_app = typer.Typer(help="Daily launchd schedule (macOS).", no_args_is_help=True)
app.add_typer(cash_app, name="cash")
app.add_typer(schedule_app, name="schedule")


def _conn(real_only: str | None = None):
    """Settings and an initialized connection. With `real_only` (an action description), refuse to run against the
    synthetic demo database, so demo data never mixes with real data or lands in reports/ and exports/."""
    from fixed_income_lab import demo

    s = load_settings()
    conn = db.connect(s.database_path)
    db.init_db(conn)
    if real_only:
        try:
            demo.refuse_if_demo(conn, real_only)
        except demo.DemoDatabaseError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from None
    return s, conn


SOURCES = ("treasury", "fred")


def _clients(s, source: str = "all"):
    if source not in ("all", *SOURCES):
        raise typer.BadParameter(f"source must be all, {', '.join(SOURCES)}")
    out = []
    if source in ("all", "treasury"):
        out.append(TreasuryClient(s.timeout_seconds, pause_seconds=s.request_pause_seconds))
    if source in ("all", "fred"):
        out.append(FredClient(s.fred_api_key, s.timeout_seconds, pause_seconds=s.request_pause_seconds))
    return out


def _print_summary(summary: IngestSummary) -> None:
    typer.echo(f"{summary.run_type} {summary.source} via {summary.transport}")
    for o in summary.outcomes:
        extra = f" latest={o.latest}" if o.latest else ""
        err = f"  [{o.error}]" if o.error else ""
        typer.echo(f"  {o.series_id:18} {o.status:11} received={o.received:6} new={o.inserted:6} "
                   f"revised={o.revised}{extra}{err}")
    typer.echo(f"new rows: {summary.new_rows}; failures: {len(summary.failures)}")


@app.command()
def init() -> None:
    """Create the database and register the series universe."""
    s, _ = _conn()
    for d in (s.reports_dir / "daily", s.exports_dir):
        d.mkdir(parents=True, exist_ok=True)
    typer.echo(f"database ready: {s.database_path}")


@app.command()
def backfill(start: str = typer.Option(None, help="ISO start date; default from settings (all history)"),
             source: str = typer.Option("all", help="all | treasury | fred")) -> None:
    """Fetch full available history (or from --start) for every configured series. Idempotent."""
    s, conn = _conn("fetch market data")
    start_date = date.fromisoformat(start) if start else s.backfill_start
    for client in _clients(s, source):
        _print_summary(ingest(conn, client, "backfill", start=start_date))


def _refresh_all(s, conn, source: str = "all") -> list[IngestSummary]:
    out = []
    for client in _clients(s, source):
        summary = ingest(conn, client, "refresh", start=s.backfill_start, lookback_days=s.refresh_lookback_days)
        _print_summary(summary)
        out.append(summary)
    return out


@app.command()
def refresh(source: str = typer.Option("all", help="all | treasury | fred")) -> None:
    """Incremental refresh from the latest stored observation (with revision lookback)."""
    s, conn = _conn("fetch market data")
    if any(x.failures for x in _refresh_all(s, conn, source)):
        raise typer.Exit(1)


@app.command()
def coverage() -> None:
    """Show stored history coverage per series."""
    _, conn = _conn()
    typer.echo(f"{'series':13} {'availability':12} {'first':10} {'last':10} {'observed':>8} {'blank':>6}")
    for c in db.coverage(conn):
        typer.echo(f"{c['series_id']:13} {c['availability']:12} {c['first_observed'] or '—':10} "
                   f"{c['last_observed'] or '—':10} {c['observed_count']:>8} {c['missing_count']:>6}")


@cash_app.command("add")
def cash_add(
    provider: str = typer.Option(..., prompt=True),
    product: str = typer.Option(..., prompt="Product name"),
    category: str = typer.Option(..., prompt=f"Category ({'/'.join(cash_mod.CATEGORIES)})"),
    rate: str = typer.Option(..., prompt="Published yield (percent, e.g. 4.05)"),
    convention: str = typer.Option(..., prompt=f"Yield convention ({'/'.join(cv.CASH_INPUT_CONVENTIONS)})"),
    source: str = typer.Option(..., prompt="Source URL or manual reference"),
    observed: str = typer.Option(date.today().isoformat(), help="Observation date (ISO)"),
    verification: str = typer.Option("published_source", help="/".join(cash_mod.VERIFICATION)),
    role: str = typer.Option(None, help=f"{'/'.join(cash_mod.ROLES)} (default: keep existing, else "
                                         "external_comparison)"),
    state_tax: str = typer.Option(None, help="taxable/exempt/partial/unknown (default by category)"),
    local_tax: str = typer.Option(None, help="taxable/exempt/partial/unknown (default by category)"),
    state_fraction: str = typer.Option(None, help="state taxable fraction 0-1 when partial"),
    local_fraction: str = typer.Option(None, help="local taxable fraction 0-1 when partial"),
    tax_basis: str = typer.Option(None, help="verified/user_assumption/simplified_estimate/unknown"),
    insurance: str = typer.Option(None, help="fdic_insured/ncua_insured/not_insured/unknown"),
    liquidity: str = typer.Option(None),
    expenses: str = typer.Option("unknown", help="expense treatment, e.g. 'net of 0.15% expense ratio'"),
    minimum: str = typer.Option(None, help="minimum balance USD"),
    notes: str = typer.Option(""),
) -> None:
    """Record a published cash rate. Never overwrites history."""
    _, conn = _conn()
    try:
        obs = cash_mod.CashObservationIn(
            provider=provider, product_name=product, category=category, published_yield=rate,
            yield_convention=convention, observation_date=observed, source_reference=source,
            verification_status=verification,
            state_tax_treatment=state_tax, local_tax_treatment=local_tax, state_taxable_fraction=state_fraction,
            local_taxable_fraction=local_fraction, tax_treatment_basis=tax_basis, deposit_insurance=insurance,
            liquidity=liquidity, expense_treatment=expenses, minimum_balance_usd=minimum, notes=notes)
    except ValidationError as exc:
        typer.echo(f"invalid cash observation:\n{exc}", err=True)
        raise typer.Exit(2) from None
    oid = cash_mod.add_observation(conn, obs)
    cash_mod.set_product(conn, obs.provider, obs.product_name, role=role)
    typer.echo(f"recorded cash observation #{oid}: {obs.provider} {obs.product_name} {obs.published_yield}% "
               f"({obs.yield_convention}, {obs.verification_status}) as of {obs.observation_date}")


@cash_app.command("product")
def cash_product(provider: str = typer.Option(...), product: str = typer.Option(...),
                 role: str = typer.Option(None, help="/".join(cash_mod.ROLES)),
                 liquidity_requirement: str = typer.Option(None, help="your requirement, e.g. 'same-day access'"),
                 notes: str = typer.Option(None)) -> None:
    """Set a product's role (personal holding / external comparison / acceptance test) or liquidity need."""
    _, conn = _conn()
    try:
        cash_mod.set_product(conn, provider, product, role, liquidity_requirement, notes)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    r = cash_mod.products(conn)[(provider, product)]
    typer.echo(f"{provider} — {product}: role={r['role']} liquidity_requirement={r['liquidity_requirement']!r}")


@cash_app.command("balance")
def cash_balance(provider: str = typer.Option(...), product: str = typer.Option(...),
                 amount: str = typer.Option(..., help="balance in USD"),
                 as_of: str = typer.Option(date.today().isoformat()),
                 source: str = typer.Option("manual entry")) -> None:
    """Record a balance for a personal holding (append-only)."""
    _, conn = _conn()
    try:
        bal = cash_mod.BalanceIn(provider=provider, product_name=product, balance_usd=amount, as_of_date=as_of,
                                 source_reference=source)
    except ValidationError as exc:
        typer.echo(f"invalid balance:\n{exc}", err=True)
        raise typer.Exit(2) from None
    bid = cash_mod.add_balance(conn, bal)
    typer.echo(f"recorded balance #{bid}: {provider} {product} ${bal.balance_usd} as of {bal.as_of_date}")


@cash_app.command("list")
def cash_list(history: bool = typer.Option(False, "--history", help="show every observation")) -> None:
    """List latest (or all) cash observations."""
    _, conn = _conn()
    rows = cash_mod.all_observations(conn) if history else cash_mod.latest_by_product(conn)
    meta = cash_mod.products(conn)
    if not rows:
        typer.echo("no cash observations recorded")
    for r in rows:
        pm = meta.get((r["provider"], r["product_name"]))
        typer.echo(f"#{r['id']:<4} {r['observation_date']} [{pm['role'] if pm else 'external_comparison'}] "
                   f"{r['provider']} — {r['product_name']} ({r['verification_status']}) "
                   f"[{r['category']}] {r['published_yield']}% {r['yield_convention']} "
                   f"state={r['state_tax_treatment']} local={r['local_tax_treatment']} "
                   f"basis={r['tax_treatment_basis']} src={r['source_reference']}")


def _context(capital: str | None = None, real_only: str | None = None):
    from fixed_income_lab.reports.daily import build_context

    s, conn = _conn(real_only)
    return s, build_context(conn, s, capital=Decimal(capital) if capital else None)


@cash_app.command("compare")
def cash_compare(capital: str = typer.Option(None, help="capital in USD")) -> None:
    """Print the after-tax Cash Desk comparison."""
    s, ctx = _context(capital)
    d = ctx.desk
    typer.echo(f"Capital ${fmt(d.capital_usd)} | tax profile: {d.tax_profile.label} [{d.tax_profile.status}]")
    for r in d.rows:
        tag = "BENCHMARK" if r.kind == "market_benchmark" else (r.role.split("_")[0] + ("" if r.eligible else "*"))
        typer.echo(f"  {tag:10} {(r.provider or '') + ' ' + r.name:58.58} pub={fmt(r.published_yield, 3):>6}% "
                   f"eay={fmt(r.comparable.value, 3):>6}% tax={fmt(r.effective_tax_rate, 2):>6}% "
                   f"after-tax={fmt(r.after_tax_yield, 3):>6}% income=${fmt(r.annual_income):>9} "
                   f"[{r.freshness.status}]")
        typer.echo(f"             normalize: {r.comparable.formula}")
        typer.echo(f"             tax rate:  {r.tax_rate_formula}")
        typer.echo(f"             after-tax: {r.after_tax_formula}")
        for c in r.ineligible_reasons:
            typer.echo(f"             - not ranked: {c}")


@app.command()
def report() -> None:
    """Generate the daily cash & rates report (Markdown + JSON) from stored data."""
    from fixed_income_lab.reports.daily import write_report

    s, ctx = _context(real_only="write reports")
    md, js = write_report(ctx, s)
    typer.echo(f"report: {md}\n        {js}")


def _write_exports(s, ctx) -> list:
    from fixed_income_lab.exports import capital_alternatives as ca
    from fixed_income_lab.exports import fund_research as fx
    from fixed_income_lab.exports.market_benchmarks import write_export

    out = [write_export(ctx, s.exports_dir)]
    if ctx.capital is not None:
        out.append(ca.write_export(ctx.capital, ctx.generated_at, ctx.nominal.curve_date, s.exports_dir))
    elif ctx.capital_note:
        typer.echo(f"capital alternatives export skipped: {ctx.capital_note}", err=True)
    if ctx.funds is not None:
        out.append(fx.write_export(ctx.funds, ctx.fund_observations or [], ctx.generated_at, s.exports_dir))
    elif ctx.funds_note:
        typer.echo(f"fund research export skipped: {ctx.funds_note}", err=True)
    if ctx.credit is not None:
        from fixed_income_lab.exports import credit_research as crx

        out.append(crx.write_export(ctx.credit, ctx.credit_observations or [], s, ctx.generated_at, s.exports_dir,
                                    ctx.funds.views if ctx.funds else None))
    elif ctx.credit_note:
        typer.echo(f"credit research export skipped: {ctx.credit_note}", err=True)
    return out


@app.command()
def export() -> None:
    """Write the versioned JSON research exports (market_benchmarks, capital_alternatives, fund_research, credit)."""
    s, ctx = _context(real_only="write exports")
    for p in _write_exports(s, ctx):
        typer.echo(f"export: {p}")


@app.command()
def daily() -> None:
    """Refresh → recalculate → compare cash → report → export. Safe to re-run."""
    from fixed_income_lab.reports.daily import write_report

    s, conn = _conn("run the daily refresh, report and exports")
    summaries = _refresh_all(s, conn)
    if s.credit.enabled and s.credit.refresh_in_daily:
        _credit_ingest(s, conn, "refresh")  # failures are printed and flagged in the report; never fatal
    s, ctx = _context()
    md, _ = write_report(ctx, s)
    out = ", ".join(str(p) for p in _write_exports(s, ctx))
    typer.echo(f"market as-of {ctx.nominal.curve_date} ({ctx.nominal.source}); report {md}; exports {out}")
    if any(x.failures for x in summaries):
        typer.echo("source failures recorded; report and export flag them", err=True)
        raise typer.Exit(1)


buckets_app = typer.Typer(help="Capital buckets: future capital needs used for maturity matching", no_args_is_help=True)
app.add_typer(buckets_app, name="buckets")


@buckets_app.command("templates")
def buckets_templates() -> None:
    """List optional bucket templates (no amounts; nothing is allocated automatically)."""
    from fixed_income_lab.research.buckets import TEMPLATES

    for key, (name, purpose) in TEMPLATES.items():
        typer.echo(f"{key:32} {name} — {purpose}")


@buckets_app.command("add")
def buckets_add(
    name: str = typer.Option(None, help="bucket name (or use --template)"),
    template: str = typer.Option(None, help="template key from `buckets templates`"),
    amount: str = typer.Option(..., help="target amount in USD"),
    basis: str = typer.Option("hypothetical", help="hypothetical | actual"),
    required: str = typer.Option(None, help="expected requirement date (ISO)"),
    earliest: str = typer.Option(None, help="earliest potential withdrawal date (ISO)"),
    min_liquidity: str = typer.Option("0", help="minimum immediately available liquidity (USD)"),
    early_ok: bool = typer.Option(False, "--early-liquidation-ok", help="early liquidation is acceptable"),
    purpose: str = typer.Option(None), notes: str = typer.Option(""),
) -> None:
    """Add or update a capital bucket (by name)."""
    from fixed_income_lab.research import buckets as bk

    if template:
        if template not in bk.TEMPLATES:
            raise typer.BadParameter(f"unknown template; choose from {', '.join(bk.TEMPLATES)}")
        name = name or bk.TEMPLATES[template][0]
        purpose = purpose or bk.TEMPLATES[template][1]
    if not name:
        raise typer.BadParameter("give --name or --template")
    _, conn = _conn()
    try:
        b = bk.BucketIn(name=name, purpose=purpose or "", amount_usd=amount, amount_basis=basis,
                        required_date=required, earliest_withdrawal_date=earliest,
                        min_immediate_liquidity_usd=min_liquidity, early_liquidation_acceptable=early_ok, notes=notes)
    except ValidationError as exc:
        typer.echo(f"invalid bucket:\n{exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(f"saved bucket #{bk.save_bucket(conn, b)}: {b.name} ${b.amount_usd} ({b.amount_basis})")


@buckets_app.command("list")
def buckets_list() -> None:
    """List configured capital buckets."""
    from fixed_income_lab.research import buckets as bk

    _, conn = _conn()
    rows = bk.list_buckets(conn)
    if not rows:
        typer.echo("no capital buckets configured")
    for b in rows:
        typer.echo(f"#{b.id:<3} {b.name:32} ${fmt(b.amount_usd):>12} [{b.amount_basis}] "
                   f"required={b.required_date or '—'} earliest={b.earliest_withdrawal_date or '—'} "
                   f"min_liquidity=${fmt(b.min_immediate_liquidity_usd)} "
                   f"early_liquidation={'ok' if b.early_liquidation_acceptable else 'not acceptable'}")


@buckets_app.command("remove")
def buckets_remove(bucket_id: int) -> None:
    """Remove a capital bucket by id."""
    from fixed_income_lab.research import buckets as bk

    _, conn = _conn()
    if not bk.delete_bucket(conn, bucket_id):
        typer.echo(f"no bucket #{bucket_id}", err=True)
        raise typer.Exit(1)
    typer.echo(f"removed bucket #{bucket_id}")


def _parse_requirement(text: str, start: date):
    from fixed_income_lab.research.ladders import Requirement, add_months

    parts = [p.strip() for p in text.split("|")]
    if len(parts) != 3:
        raise typer.BadParameter(f"requirement {text!r}: use 'name|amount|YYYY-MM-DD' or 'name|amount|+N' (months)")
    name, amount, when = parts
    d = add_months(start, int(when[1:])) if when.startswith("+") else date.fromisoformat(when)
    return Requirement(name, Decimal(amount.replace(",", "").lstrip("$")), d, "user_entered")


@app.command()
def ladder(
    capital: str = typer.Option(None, help="hypothetical capital (default [cash_desk] default_capital_usd)"),
    cash: str = typer.Option(None, help="cash allocation for the cash+ladder strategy"),
    apy: str = typer.Option(None, help="bank APY %% (default: latest personal holding's APY)"),
    horizon: int = typer.Option(None, help="research horizon in months"),
    no_roll: bool = typer.Option(False, "--no-roll", help="hold to maturity, proceeds to cash"),
    mode: str = typer.Option(None, help="gross_reinvested | after_tax_reinvested | interest_distributed"),
    requirement: list[str] = typer.Option(None, "--requirement", "-r",  # noqa: B008
                                          help="'name|amount|date or +months'"),
    examples: bool = typer.Option(False, "--examples", help="add hypothetical example capital requirements"),
) -> None:
    """Compare hypothetical cash and Treasury bill ladder strategies (benchmark-based model, not quotes)."""
    from fixed_income_lab.research import buckets as bk
    from fixed_income_lab.research import ladders as L

    s, conn = _conn()
    s, ctx = _context()
    cm = s.capital_maturity
    cash_rate = L.default_cash_rate(conn, cm.fallback_cash_apy)
    if apy:
        cash_rate = L.CashRate(Decimal(apy), "user-entered APY", "assumption")
    if cash_rate is None:
        typer.echo("no cash APY recorded; pass --apy", err=True)
        raise typer.Exit(2)
    stored = bk.list_buckets(conn)
    reqs = bk.requirements_from(stored) + [_parse_requirement(r, ctx.today) for r in requirement or []]
    if examples:
        reqs += L.example_requirements(ctx.today)
    cfg = L.BuilderConfig(
        capital=Decimal(capital) if capital else s.default_capital_usd,
        cash_usd=Decimal(cash) if cash else cm.cash_allocation_usd, ladder_terms=cm.ladder_terms,
        single_term=cm.single_term, custom=cm.custom_allocation_usd, rolling=not no_roll and cm.rolling,
        min_liquidity=bk.total_min_liquidity(stored), horizon_months=horizon or cm.horizon_months,
        reinvestment=mode or cm.reinvestment, cash_follows_shift=cm.cash_follows_scenario,
        checkpoint_months=cm.checkpoint_months)
    try:
        comp = L.compare(cfg, L.term_yields(ctx.snapshot), cash_rate, s.tax_profile, ctx.today, reqs)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    typer.echo(L.HYPOTHETICAL_NOTE)
    for a in L.assumptions(comp):
        typer.echo(f"  - {a}")
    for sid, r in comp.results.items():
        if not r.ok:
            typer.echo(f"\n{r.spec.label}: NOT MODELED — {r.unavailable}")
            continue
        typer.echo(f"\n{r.spec.label} [{r.spec.note}]")
        bills = ", ".join(f"{k} ${fmt(a)}" for k, a in r.spec.allocations)
        typer.echo(f"  cash ${fmt(r.spec.cash_usd)} | bills {bills or 'none'}")
        typer.echo(f"  gross ${fmt(r.gross_income)} | est. tax ${fmt(r.tax)} | after-tax ${fmt(r.after_tax_income)} "
                   f"({fmt(r.after_tax_annualized, 3)}%/yr) | WAM {fmt(r.wam_days_total, 0)} d | "
                   f"variable-rate income {fmt(r.variable_rate_income_share, 1)}% | +100bp MTM "
                   f"${fmt(r.mtm_plus_100bp)} | liquidity shortfall ${fmt(comp.liquidity_shortfall[sid])}")
        typer.echo("  accessible w/o early sale: " + " | ".join(
            f"{d}: ${fmt(r.snapshots[d].accessible_if_rolling_stopped)}" for d in [ctx.today, *comp.checkpoints]))
        for w in r.warnings:
            typer.echo(f"  ! {w}")
        for m in comp.matches[sid]:
            q = m.requirement
            if not m.evaluated:
                typer.echo(f"  req {q.name} ${fmt(q.amount)} by {q.date}: {m.flags[0]}")
                continue
            typer.echo(f"  req {q.name} ${fmt(q.amount)} by {q.date} [{q.basis}]: accessible "
                       f"${fmt(m.accessible_if_rolling_stopped)}, shortfall ${fmt(m.shortfall)}, "
                       f"locked ${fmt(m.locked)}"
                       f"{' — EARLY SALE NEEDED' if m.depends_on_early_liquidation else ''}"
                       f"{' — EXCEEDS CAPITAL' if m.insufficient_capital else ''}")
    typer.echo("\nscenarios (after-tax income): " + " | ".join(comp.results))
    for row in comp.scenarios:
        typer.echo(f"  {row.shift_bps:+5d} bp: " + " | ".join(
            f"${fmt(r.after_tax_income)}" if r.ok else "n/a" for r in row.results.values()))
    typer.echo(f"tax conventions ({comp.tax_mode_strategy}): " + " | ".join(
        f"{m}: after-tax ${fmt(r.after_tax_income)}" for m, r in comp.tax_modes.items() if r.ok))


@app.command()
def study(out: str = typer.Option(None, help="output path; default reports/study/study-guide-<as-of>.md"),
          omit_licensed: bool = typer.Option(False, help="leave out licensed ICE BofA / Moody's values (use for the "
                                             "committed docs/study-guide.md)")) -> None:
    """Write the bond study guide, computed from the valuation engine and the latest benchmarks."""
    from pathlib import Path

    from fixed_income_lab.research.ladders import default_cash_rate
    from fixed_income_lab.research.study import MissingReference, build_study_guide

    s, conn = _conn()
    cash_rate = default_cash_rate(conn, s.capital_maturity.fallback_cash_apy)
    s, ctx = _context()
    fund_part = None
    if ctx.funds is not None:
        from fixed_income_lab.research.fund_study import fund_sections

        fund_part = fund_sections(ctx.funds, conn)
    credit_part = None
    if ctx.credit is not None:
        from fixed_income_lab.research.credit_study import credit_sections

        credit_part = credit_sections(ctx.credit, s, ctx.funds.views if ctx.funds else None, omit_licensed)
    try:
        text = build_study_guide(ctx.snapshot, ctx.generated_at, cash_rate, s.tax_profile, ctx.today, fund_part,
                                 credit_part)
    except MissingReference as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    from fixed_income_lab import demo

    if demo.is_demo(conn):
        text = (f"> **{demo.NOTE}** This guide was generated from the demo database (`fixed-income-lab demo`), so "
                "every market, fund and credit figure in it is invented; the formulas and methods are real. Run "
                "`fixed-income-lab study` against your own database for figures computed from real data.\n\n" + text)
    default = (s.database_path.parent / "study-guide.md" if demo.is_demo(conn)
               else s.root / "reports" / "study" / f"study-guide-{ctx.nominal.curve_date}.md")
    path = Path(out) if out else default
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    typer.echo(f"study guide: {path}")


@app.command()
def demo(path: str = typer.Option("data/demo/fixed_income_lab.sqlite", help="where to write the demo database"),
         end: str = typer.Option(None, help="last business day of the synthetic history (default: yesterday)")) -> None:
    """Build a SYNTHETIC demonstration database (invented data, no downloads) to explore the app."""
    from pathlib import Path

    from fixed_income_lab import demo as demo_mod

    s = load_settings()
    target = Path(path) if Path(path).is_absolute() else s.root / path
    if target.resolve() == s.database_path.resolve() and not demo_mod.is_demo_path(target):
        typer.echo("refusing: that path is the configured research database", err=True)
        raise typer.Exit(2)
    try:
        counts = demo_mod.build(target, _universe(s), date.fromisoformat(end) if end else None)
    except demo_mod.DemoDatabaseError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    typer.echo(f"demo database: {target} ({', '.join(f'{k}={v}' for k, v in counts.items())})")
    typer.echo(demo_mod.NOTE)
    typer.echo(f"explore it:  FIL_DB_PATH={path} uv run fixed-income-lab web")


@app.command()
def web(port: int = typer.Option(None, help="override configured port"),
        host: str = typer.Option(None)) -> None:
    """Run the local web application."""
    import uvicorn

    s = load_settings()
    bind = host or s.web_host
    if bind not in ("127.0.0.1", "localhost", "::1"):
        typer.echo(f"warning: binding to {bind} exposes this unauthenticated app (including its forms) to other "
                   "machines on the network. The default is 127.0.0.1.", err=True)
    os.environ["FIL_WEB_BIND"] = bind  # the app's Host-header check relaxes only for a non-local bind
    uvicorn.run("fixed_income_lab.web.app:app", host=bind, port=port or s.web_port)


@schedule_app.command("install")
def schedule_install(force: bool = typer.Option(False, help="install despite timezone mismatch")) -> None:
    from fixed_income_lab import scheduling

    s = load_settings()
    path = scheduling.install(s, force)
    typer.echo(f"installed {path} — weekdays {s.schedule_hour:02d}:{s.schedule_minute:02d} local time")
    typer.echo(scheduling.status(s.schedule_label))


@schedule_app.command("uninstall")
def schedule_uninstall() -> None:
    from fixed_income_lab import scheduling

    scheduling.uninstall(load_settings().schedule_label)
    typer.echo("uninstalled")


@schedule_app.command("status")
def schedule_status() -> None:
    from fixed_income_lab import scheduling

    typer.echo(scheduling.status(load_settings().schedule_label))


if __name__ == "__main__":
    app()


# ------------------------------------------------------------------------------------------------ v0.4 funds

funds_app = typer.Typer(help="Fixed-income fund research desk (research watchlist; nothing is bought or ranked).",
                        no_args_is_help=True)
app.add_typer(funds_app, name="funds")


def _universe(s):
    from fixed_income_lab.research.funds import load_universe

    return load_universe(s.root, s.funds.universe_path)


@funds_app.command("fields")
def funds_fields() -> None:
    """List the fund characteristic fields and the yield convention each one carries."""
    from fixed_income_lab.research.funds import FIELDS

    for f in FIELDS.values():
        typer.echo(f"{f.key:40} {f.kind:8} {f.unit:6} {f.convention or '':32} {f.label}")


@funds_app.command("observe")
def funds_observe(
    ticker: str, field: str, value: str,
    as_of: str = typer.Option(..., help="as-of date printed by the source (ISO)"),
    source_ref: str = typer.Option(..., help="URL or description of where the value was read"),
    verification: str = typer.Option("user_reported_unconfirmed",
                                     help="published_source | user_reported_unconfirmed | user_assumption"),
    notes: str = typer.Option(""),
) -> None:
    """Record one manual fund observation (append-only). Example: funds observe VMFXX sec_yield_7d_pct 3.95 ..."""
    from fixed_income_lab.research.funds import ObservationIn, record_observation

    s, conn = _conn()
    if ticker.upper() not in _universe(s).funds:
        raise typer.BadParameter(f"{ticker} is not in the research universe ({s.funds.universe_path})")
    try:
        o = ObservationIn(ticker=ticker, field=field, value=value, as_of_date=as_of, source="MANUAL",
                          source_reference=source_ref, verification_status=verification, notes=notes)
    except ValidationError as exc:
        raise typer.BadParameter(str(exc)) from exc
    outcome = record_observation(conn, o, db.utcnow())
    conn.commit()
    typer.echo(f"{o.ticker} {o.field} = {o.value} as of {o.as_of_date} [{o.verification_status}]: {outcome}")


@funds_app.command("import-prices")
def funds_import_prices(ticker: str, path: str, source: str = typer.Option(...), source_ref: str = typer.Option(...),
                        price_type: str = typer.Option("nav", help="nav | market_close")) -> None:
    """Import an unadjusted price CSV (columns date,value) with its provenance."""
    from pathlib import Path

    from fixed_income_lab.research.fund_ingest import import_prices

    s, conn = _conn()
    typer.echo(import_prices(conn, ticker, Path(path).read_text(), price_type, source, source_ref, db.utcnow()))


@funds_app.command("import-distributions")
def funds_import_distributions(ticker: str, path: str, source: str = typer.Option(...),
                               source_ref: str = typer.Option(...)) -> None:
    """Import a distribution CSV (columns ex_date,total) with its provenance."""
    from pathlib import Path

    from fixed_income_lab.research.fund_ingest import import_distributions

    s, conn = _conn()
    typer.echo(import_distributions(conn, ticker, Path(path).read_text(), source, source_ref, db.utcnow()))


def _desk(s, conn, with_modeled: bool = True):
    from fixed_income_lab.market import freshness as fr
    from fixed_income_lab.research.fund_research import build_desk

    return build_desk(conn, s, fr.today_in(s.timezone), with_modeled=with_modeled)


@funds_app.command("list")
def funds_list(category: str = typer.Option(None, help="filter by category key")) -> None:
    """The research universe with standardized yields, duration, expense ratio and data quality."""
    s, conn = _conn()
    desk = _desk(s, conn, with_modeled=False)
    typer.echo(f"{'fund':6} {'category':38} {'std yield (as of)':26} {'duration':16} {'expense':8} data")
    for v in desk.views.values():
        if category and v.fund.category != category:
            continue
        y = f"{v.yield_obs.value}% {v.yield_obs.field.split('_')[2]} ({v.yield_obs.as_of})" if v.yield_obs else "—"
        d = f"{v.duration.value} y" if v.duration else "—"
        e = f"{v.expense.value}%" if v.expense else "—"
        miss = ", ".join(v.quality.missing) or "complete"
        typer.echo(f"{v.ticker:6} {v.fund.category_label:38} {y:26} {d:16} {e:8} {miss}")


@funds_app.command("show")
def funds_show(ticker: str) -> None:
    """One fund: characteristics with provenance, performance, drawdown, tax and rate scenarios."""
    s, conn = _conn()
    desk = _desk(s, conn, with_modeled=False)
    v = desk.views.get(ticker.upper())
    if v is None:
        raise typer.BadParameter(f"{ticker} is not in the enabled research universe")
    typer.echo(f"{v.ticker} — {v.name} ({v.fund.issuer}; {v.fund.category_label}; research only)")
    for o in v.obs.values():
        typer.echo(f"  {o.spec.label:52} {o.value:>22} {o.spec.unit:5} as of {o.as_of} [{o.source}, "
                   f"{o.verification}]")
    if v.series:
        typer.echo(f"  performance: {v.series.label} ({v.series.kind_label}, {v.series.frequency})")
        for r in v.trailing:
            val = r.annualized_pct if r.annualized_pct is not None else r.total_pct
            typer.echo(f"    {r.label:22} {'—' if val is None else f'{val:.2f}%':>10}  {r.note}")
        if v.drawdown:
            typer.echo(f"    max drawdown {v.drawdown.depth_pct:.2f}% ({v.drawdown.peak_date} → "
                       f"{v.drawdown.trough_date}; recovered {v.drawdown.recovery_date or 'not yet'})")
        for n in v.performance_notes:
            typer.echo(f"    note: {n}")
    typer.echo(f"  tax: {v.tax.status}; {v.tax.formula or '—'}")
    for n in v.tax.notes:
        if n:
            typer.echo(f"    {n}")
    for sc in v.scenarios:
        typer.echo(f"  {sc.shift_bps:+5d} bp → {sc.price_change_pct:+.2f}% (−duration × Δy, {v.duration.spec.label})")


@funds_app.command("compare")
def funds_compare(keys: list[str], start: str = typer.Option(None), end: str = typer.Option(None)) -> None:
    """Aligned-period comparison of funds (tickers) and modeled Treasury strategies (model_* keys)."""
    from fixed_income_lab.research.fund_research import compare

    s, conn = _conn()
    desk = _desk(s, conn)
    comp = compare(desk, [k if k.startswith("model_") else k.upper() for k in keys],
                   date.fromisoformat(start) if start else None, date.fromisoformat(end) if end else None)
    if comp.missing:
        typer.echo(f"no performance series for: {', '.join(comp.missing)}", err=True)
    if comp.aligned is None:
        typer.echo("no overlapping period", err=True)
        raise typer.Exit(1)
    a = comp.aligned
    typer.echo(f"aligned {a.start} → {a.end} ({a.frequency}, {len(a.dates)} common dates)")
    for se in comp.series:
        st = comp.stats.get(se.key)
        if st is None:
            continue
        ann = f"{st.annualized_pct:.2f}%" if st.annualized_pct is not None else "—"
        vol = f"{st.volatility_pct:.2f}%" if st.volatility_pct is not None else "—"
        dd = f"{st.drawdown.depth_pct:.2f}%" if st.drawdown else "—"
        typer.echo(f"  {se.key:16} {se.kind_label:30} total {st.total_pct:8.2f}%  ann. {ann:>8}  vol {vol:>7}  "
                   f"max DD {dd:>8}  growth of 10,000 → {a.growth[se.key][-1]:,.0f}")


# ----------------------------------------------------------------------------------------------- v0.5 credit

credit_app = typer.Typer(help="Credit market intelligence: ICE BofA spreads and Moody's yields (research only).",
                         no_args_is_help=True)
app.add_typer(credit_app, name="credit")


def _credit_ingest(s, conn, run_type: str):
    from fixed_income_lab.market.credit_ingest import ingest as credit_ingest

    client = FredClient(s.fred_api_key, s.timeout_seconds, pause_seconds=s.credit.request_pause_seconds)
    summary = credit_ingest(conn, client, run_type)
    _print_summary(summary)
    return summary


@credit_app.command("backfill")
def credit_backfill() -> None:
    """Fetch all history FRED serves for every credit series (ICE BofA: latest ~3 years only)."""
    s, conn = _conn("fetch credit data")
    if _credit_ingest(s, conn, "backfill").failures:
        raise typer.Exit(1)


@credit_app.command("refresh")
def credit_refresh() -> None:
    """Incremental refresh of the credit series (latest stored − 14 days)."""
    s, conn = _conn("fetch credit data")
    if _credit_ingest(s, conn, "refresh").failures:
        raise typer.Exit(1)


def _credit_desk(s, conn):
    from fixed_income_lab.market import freshness as fr
    from fixed_income_lab.research.credit import build_credit_desk

    return build_credit_desk(conn, s, fr.today_in(s.timezone))


@credit_app.command("show")
def credit_show() -> None:
    """Latest spreads and yields with changes, sample statistics and freshness."""
    s, conn = _conn()
    desk = _credit_desk(s, conn)
    typer.echo(f"{'series':20} {'latest':>10} {'date':10} {'Δ1':>6} {'Δ5':>6} {'Δ21':>6} {'Δ63':>6} {'pctile':>6} "
               "sample")
    for st in list(desk.series.values()) + list(desk.differentials.values()):
        if not st.points:
            typer.echo(f"{st.key:20} {'—':>10} {st.freshness.status} {st.availability_detail}")
            continue
        d, v = st.latest
        ch = " ".join(f"{c.change:>+6.0f}" if c else f"{'—':>6}" for c in st.changes.values())
        pct = f"{st.stats.percentile:>6.0f}" if st.stats else f"{'—':>6}"
        typer.echo(f"{st.key:20} {v:>10.2f} {d} {ch} {pct} {st.stats.sample_label if st.stats else ''}"
                   f" [{st.unit}]")


@credit_app.command("cycles")
def credit_cycles(period: str = typer.Option(None, help="period key from [credit] periods")) -> None:
    """Spread, yield and fund behaviour over the configured historical research windows."""
    from fixed_income_lab.market import freshness as fr
    from fixed_income_lab.research.credit import cycle, parse_periods
    from fixed_income_lab.research.fund_research import build_desk

    s, conn = _conn()
    desk = _credit_desk(s, conn)
    funds = build_desk(conn, s, fr.today_in(s.timezone), with_modeled=False).views
    for p in parse_periods(list(s.credit.periods)):
        if period and p.key != period:
            continue
        r = cycle(desk, p, funds)
        typer.echo(f"\n{p.name}: {p.start} to {p.end or 'latest'}")
        for key, ep, why in r.spreads + r.yields + r.treasury:
            if ep is None:
                typer.echo(f"  {key:20} withheld: {why}")
            else:
                typer.echo(f"  {key:20} start {ep.start:.2f} ({ep.start_date}) peak {ep.peak:.2f} ({ep.peak_date}) "
                           f"end {ep.end:.2f} ({ep.end_date}) widening {ep.widening:+.2f} net {ep.net:+.2f} {ep.unit}")
        for t, st, why in r.funds:
            if st is None:
                typer.echo(f"  {t:20} withheld: {why}")
            else:
                dd = f"{st.drawdown.depth_pct:.2f}%" if st.drawdown else "—"
                typer.echo(f"  {t:20} total return {st.total_pct:+.2f}%  max drawdown {dd}  ({why})")


@credit_app.command("premium")
def credit_premium(spread: str = typer.Option(None, help="spread in bps; default latest HY OAS"),
                   pd: str = typer.Option(None, help="annual default probability, %"),
                   recovery: str = typer.Option(None, help="recovery rate, %"),
                   amount: str = typer.Option("10000", help="hypothetical amount, USD")) -> None:
    """Hypothetical expected credit loss and residual spread (all inputs are assumptions)."""
    from fixed_income_lab.research import credit_premium as cp

    s, conn = _conn()
    src = "user assumption"
    if spread is None:
        hy = _credit_desk(s, conn).series["BAMLH0A0HYM2"]
        if not hy.points:
            raise typer.BadParameter("no stored HY OAS; pass --spread")
        spread, src = str(hy.latest[1]), f"observed ICE BofA US HY OAS on {hy.latest[0]}"
    i = cp.PremiumInputs(Decimal(spread), Decimal(pd or s.credit.premium_default_probability_pct),
                         Decimal(recovery or s.credit.premium_recovery_pct), Decimal(amount), src)
    r = cp.premium(i)
    typer.echo(f"spread {i.spread_bps} bps ({src}); default probability {i.default_probability_pct}% and recovery "
               f"{i.recovery_pct}% are hypothetical")
    typer.echo(f"expected loss {r.expected_loss_bps:.1f} bps = {i.default_probability_pct}% × (1 − {i.recovery_pct}%)"
               f"; residual {r.residual_bps:.1f} bps; breakeven default probability {r.breakeven_pd_pct:.2f}%")
    typer.echo(f"on ${i.amount_usd:,}: spread ${r.spread_usd:,.2f}/yr, expected loss ${r.expected_loss_usd:,.2f}, "
               f"residual ${r.residual_usd:,.2f}")
    typer.echo(cp.NOT_PROFIT)
