"""Deterministic daily cash and rates research report (Markdown + JSON) from stored observations.

Reports are keyed by the market as-of observation date: regenerating for the same date replaces
that date's files instead of creating duplicates. No LLM is involved.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fixed_income_lab.config import Settings
from fixed_income_lab.decimals import fmt, to_str
from fixed_income_lab.market import curves
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import (
    SELECTION_RULE,
    BenchmarkState,
    Change,
    MarketSnapshot,
    SourceComparison,
    build_snapshot,
    compare_sources,
)
from fixed_income_lab.market.series import NOMINAL, REAL, SOURCE_LABELS, SOURCE_PREFERENCE, benchmark_ids
from fixed_income_lab.research import cash as cash_mod
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import credit as cr
from fixed_income_lab.research import fund_research as frs
from fixed_income_lab.research import ladders
from fixed_income_lab.research import observations as ro
from fixed_income_lab.storage import db
from fixed_income_lab.storage.files import atomic_write_json, atomic_write_text

REPORT_SCHEMA_VERSION = "1.4"
GAP_DAYS = 45
DISCLAIMER = ("Research only. Treasury par yields are benchmarks, not executable quotes. Manually entered cash "
              "rates are user records, not verified current offers. After-tax figures use a simplified "
              "marginal-rate model and an illustrative tax profile unless marked user_confirmed. Nothing here is "
              "a recommendation to buy or sell, and no transaction is executed.")

SUMMARY_BENCHMARKS = ("us_treasury_1m", "us_treasury_2m", "us_treasury_3m", "us_treasury_4m", "us_treasury_6m",
                      "us_treasury_1y", "us_treasury_2y", "us_treasury_5y", "us_treasury_10y", "us_treasury_30y",
                      "us_treasury_real_5y", "us_treasury_real_10y", "us_treasury_real_30y")


@dataclass
class ResearchContext:
    generated_at: datetime
    today: date
    snapshot: MarketSnapshot
    nominal: curves.Curve
    real: curves.Curve
    nominal_prior: curves.Curve
    real_prior: curves.Curve
    desk: cash_mod.CashDesk
    observations: list[ro.ResearchObservation]
    data_quality: dict
    last_successful_refresh: str | None
    source_comparison: SourceComparison
    capital: ladders.Comparison | None = None
    capital_note: str | None = None
    funds: frs.FundDesk | None = None
    fund_observations: list[frs.FundObservation] | None = None
    funds_note: str | None = None
    credit: cr.CreditDesk | None = None
    credit_observations: list[cr.CreditObservation] | None = None
    credit_note: str | None = None


def build_context(conn: sqlite3.Connection, settings: Settings, now: datetime | None = None,
                  capital: Decimal | None = None, with_funds: bool = True, with_credit: bool = True
                  ) -> ResearchContext:
    now = (now or datetime.now(UTC)).replace(microsecond=0)
    today = fr.today_in(settings.timezone, now)
    snap = build_snapshot(conn, today, settings.market_stale_after_business_days)
    nominal = curves.curve_on(conn, NOMINAL)
    real = curves.curve_on(conn, REAL)
    prior_target = curves.one_month_before(nominal.curve_date) if nominal.curve_date else None
    nominal_prior = curves.curve_on(conn, NOMINAL, prior_target, nominal.source) if prior_target else nominal
    real_prior = curves.curve_on(conn, REAL, prior_target, real.source) if prior_target else real
    desk = cash_mod.build_cash_desk(conn, snap, settings.tax_profile, capital or settings.default_capital_usd,
                                    settings.cash_benchmark_series, settings.primary_benchmark_series,
                                    settings.cash_stale_after_days)
    obs = ro.evaluate(snap, desk, settings, db.iso(now))
    comparison = compare_sources(conn, today)
    capital, note = None, None
    if settings.capital_maturity.enabled:
        capital = ladders.comparison_from_settings(conn, settings, snap, today)
        if capital is None:
            note = "not computed: no APY-quoted cash product recorded and no fallback_cash_apy configured"
    else:
        note = "disabled in settings ([capital_maturity] enabled = false)"
    funds, fund_obs, funds_note = None, None, None
    if not with_funds:
        funds_note = "not built for this view"
    elif settings.funds.enabled:
        try:
            funds = frs.build_desk(conn, settings, today, cash=desk)
            fund_obs = frs.research_observations(conn, funds, settings)
        except (OSError, ValueError) as exc:
            funds_note = f"fund research unavailable: {exc}"
    else:
        funds_note = "disabled in settings ([funds] enabled = false)"
    credit, credit_obs, credit_note = None, None, None
    if not with_credit:
        credit_note = "not built for this view"
    elif settings.credit.enabled:
        credit = cr.build_credit_desk(conn, settings, today)
        credit_obs = cr.research_observations(credit, settings, funds.views if funds else None)
    else:
        credit_note = "disabled in settings ([credit] enabled = false)"
    return ResearchContext(now, today, snap, nominal, real, nominal_prior, real_prior, desk, obs,
                           data_quality(conn, snap, desk, comparison), db.last_successful_ingestion(conn), comparison,
                           capital, note, funds, fund_obs, funds_note, credit, credit_obs, credit_note)


def _gaps(points: list) -> list[dict]:
    out = []
    for (d0, _), (d1, _) in zip(points, points[1:], strict=False):
        if (d1 - d0).days > GAP_DAYS:
            out.append({"from": d0.isoformat(), "to": d1.isoformat(), "calendar_days": (d1 - d0).days})
    return out


def comparison_dict(c: SourceComparison) -> dict:
    return {
        "overlapping_observations": c.overlapping_observations,
        "differing_observations": c.differing_observations,
        "max_abs_diff_bps": to_str(c.max_abs_diff_bps, 2) if c.max_abs_diff_bps is not None else None,
        "recent_differences": [{"benchmark_id": d.benchmark_id, "observation_date": d.observation_date.isoformat(),
                                "us_treasury_pct": to_str(d.treasury_value), "fred_pct": to_str(d.fred_value),
                                "diff_bps": to_str(d.diff_bps, 2)} for d in c.recent_differences],
        "treasury_only_recent": [{"benchmark_id": b, "observation_date": d.isoformat()}
                                 for b, d in c.treasury_only_recent],
        "treasury_only_window_days": c.window_days,
        "note": "Both sources are kept; discrepancies are reported, never reconciled or overwritten. "
                "'Treasury only' entries are normally FRED's publication lag, not disagreements.",
    }


def data_quality(conn: sqlite3.Connection, snap: MarketSnapshot, desk: cash_mod.CashDesk,
                 comparison: SourceComparison) -> dict:
    runs = db.last_runs(conn)
    cov = {c["series_id"]: c for c in db.coverage(conn)}
    series = []
    for sid, b in snap.series.items():
        c = cov.get(sid, {})
        run = runs.get(sid)
        series.append({
            "series_id": sid,
            "source": b.source,
            "benchmark_id": b.spec.benchmark_id,
            "category": b.spec.category,
            "maturity_months": b.spec.maturity_months,
            "availability": c.get("availability"),
            "freshness": b.freshness.as_dict(),
            "first_observation_date": c.get("first_observed"),
            "latest_observation_date": c.get("last_observed"),
            "observed_count": c.get("observed_count", 0),
            "missing_value_rows": c.get("missing_count", 0),
            "history_gaps_over_45_days": _gaps(snap.series_points.get(sid, [])),
            "last_run": None if run is None else {
                "status": run["status"], "finished_at": run["finished_at"], "run_type": run["run_type"],
                "error": run["error"]},
        })
    sources = []
    for src in SOURCE_PREFERENCE:
        mine = [s for s in series if s["source"] == src]
        latest = [s["latest_observation_date"] for s in mine if s["latest_observation_date"]]
        sources.append({
            "source": src, "label": SOURCE_LABELS[src],
            "latest_observation_date": max(latest) if latest else None,
            "latest_successful_ingestion": db.last_successful_ingestion(conn, src),
            "series_current": sum(s["freshness"]["status"] == fr.CURRENT for s in mine),
            "series_total": len(mine),
            "failed_series": [s["series_id"] for s in mine if s["last_run"] and s["last_run"]["status"] == "failed"],
        })
    return {
        "latest_successful_ingestion": db.last_successful_ingestion(conn),
        "sources": sources,
        "source_selection_rule": SELECTION_RULE,
        "source_comparison": comparison_dict(comparison),
        "series": series,
        "missing_series": [s["series_id"] for s in series
                           if s["freshness"]["status"] in (fr.MISSING, fr.UNAVAILABLE)],
        "stale_series": [s["series_id"] for s in series if s["freshness"]["status"] == fr.STALE],
        "source_failures": [{"series_id": s["series_id"], "error": s["last_run"]["error"],
                             "at": s["last_run"]["finished_at"]}
                            for s in series if s["last_run"] and s["last_run"]["status"] == "failed"],
        "manual_inputs_requiring_update": [
            {"provider": p.provider, "product": p.name, "observation_date": str(p.observation_date),
             "detail": "; ".join(p.ineligible_reasons) or p.freshness.detail}
            for p in desk.products if p.freshness.status != fr.CURRENT
            or p.verification_status == "user_reported_unconfirmed"],
        "coverage_limitations": [
            f"{s['series_id']} ({s['source']}): history starts {s['first_observation_date']}"
            + (f"; {len(s['history_gaps_over_45_days'])} gap(s) > {GAP_DAYS} days "
               f"({', '.join(g['from'] + '→' + g['to'] for g in s['history_gaps_over_45_days'])})"
               if s["history_gaps_over_45_days"] else "")
            for s in series if s["first_observation_date"]
        ],
    }


def changes_dict(changes: dict[str, Change]) -> dict:
    return {w: {"value_bps": to_str(c.value_bps, 2) if c.value_bps is not None else None,
                "reference_date": c.reference_date.isoformat() if c.reference_date else None}
            for w, c in changes.items()}


def row_dict(r: cash_mod.ComparisonRow) -> dict:
    return {
        "kind": r.kind,
        "name": r.name,
        "provider": r.provider,
        "category": r.category,
        "role": r.role if r.kind == "cash_product" else "government_yield_benchmark",
        "verification_status": r.verification_status if r.kind == "cash_product" else "official_source_observation",
        "source": r.source,
        "series_id": r.series_id,
        "executable_quote": False,
        "published_yield_pct": to_str(r.published_yield),
        "yield_convention": r.yield_convention,
        "comparable_annual_yield_pct": to_str(r.comparable.value, 6) if r.comparable.value is not None else None,
        "comparable_basis": cv.COMPARABLE_BASIS,
        "comparability": r.comparable.comparability,
        "comparability_note": r.comparable.note,
        "normalization_formula": r.comparable.formula,
        "effective_tax_rate_pct": to_str(r.effective_tax_rate, 4),
        "tax_rate_formula": r.tax_rate_formula,
        "after_tax_formula": r.after_tax_formula,
        "quoted_basis_after_tax_pct": to_str(r.quoted_basis_after_tax, 6)
        if r.quoted_basis_after_tax is not None else None,
        "tax_treatment": {"federal": r.tax_treatment.federal, "state": r.tax_treatment.state,
                          "local": r.tax_treatment.local, "basis": r.tax_treatment.basis,
                          "state_taxable_fraction": to_str(r.tax_treatment.state_taxable_fraction),
                          "local_taxable_fraction": to_str(r.tax_treatment.local_taxable_fraction),
                          "unknown_levels": list(r.unknown_tax_levels)},
        "after_tax_yield_pct": to_str(r.after_tax_yield, 6) if r.after_tax_yield is not None else None,
        "estimated_annual_after_tax_income_usd": to_str(r.annual_income),
        "recorded_balance_usd": to_str(r.balance_usd),
        "recorded_balance_as_of": r.balance_as_of.isoformat() if r.balance_as_of else None,
        "estimated_after_tax_income_on_balance_usd": to_str(r.income_on_balance),
        "advantage_vs_primary_benchmark_bps": to_str(r.advantage_vs_primary_bps, 3)
        if r.advantage_vs_primary_bps is not None else None,
        "break_even_yield_vs_primary_benchmark_pct": to_str(r.break_even_vs_primary, 4)
        if r.break_even_vs_primary is not None else None,
        "liquidity": r.liquidity,
        "liquidity_requirement": r.liquidity_requirement,
        "risk": r.risk,
        "observation_date": r.observation_date.isoformat() if r.observation_date else None,
        "freshness": r.freshness.as_dict(),
        "source_reference": r.source_reference,
        "rankable": r.eligible,
        "not_rankable_reasons": r.ineligible_reasons,
        "caveats": r.caveats,
    }


def _curve_dict(c: curves.Curve) -> dict:
    return {"source": c.source, "curve_date": c.curve_date.isoformat() if c.curve_date else None,
            "requested_date": c.requested_date.isoformat() if c.requested_date else None,
            "points": [{"series_id": p.spec.series_id, "maturity_months": p.spec.maturity_months,
                        "value_pct": to_str(p.value)} for p in c.points]}


def _state_dict(b: BenchmarkState) -> dict:
    return {"source": b.source, "series_id": b.spec.series_id, "value_pct": to_str(b.value),
            "observation_date": b.observation_date.isoformat() if b.observation_date else None,
            "freshness": b.freshness.status}


def cash_assumptions(desk: cash_mod.CashDesk) -> list[str]:
    p = desk.tax_profile
    out = [
        f"Tax profile '{p.label}' [{p.status}]: federal {p.federal_ordinary_rate}%, state {p.state_rate}%, "
        f"local {p.local_rate}%, NIIT {p.niit_rate}%{'' if p.niit_applies else ' (not applied)'}.",
        f"Hypothetical capital ${desk.capital_usd:,.2f} is a what-if amount, independent of recorded balances.",
        "Comparable yields are effective annual; Treasury par yields are converted from bond-equivalent by "
        "compounding at the roll frequency (estimate).",
        "Direct Treasury interest: federal + NIIT taxable, state/local exempt. Bank/sweep deposit interest: "
        "taxable at all levels. Fund state/local treatment is unknown unless entered.",
        "Only current, comparable, confirmed or published-source rates are ranked.",
    ]
    if desk.recorded_personal_balance is None:
        out.append("No balances recorded for your own cash holdings: none is assumed to be funded.")
    return out


def report_dict(ctx: ResearchContext) -> dict:
    snap, desk = ctx.snapshot, ctx.desk
    return {
        "report_type": "daily_cash_and_rates",
        "schema_version": REPORT_SCHEMA_VERSION,
        "as_of_observation_date": ctx.nominal.curve_date.isoformat() if ctx.nominal.curve_date else None,
        "as_of_source": ctx.nominal.source,
        "generated_at": db.iso(ctx.generated_at),
        "last_successful_refresh": ctx.last_successful_refresh,
        "units": {"yields": "percent", "changes": "basis_points", "curve_spreads": "basis_points",
                  "breakeven_proxies": "percent", "income": "USD"},
        "market_summary": {
            "source_selection_rule": SELECTION_RULE,
            "benchmarks": [{
                "benchmark_id": bid, "label": b.spec.label, "category": b.spec.category,
                "maturity_months": b.spec.maturity_months, "series_id": b.spec.series_id, "source": b.source,
                "value_pct": to_str(b.value), "yield_convention": b.spec.yield_convention,
                "observation_date": b.observation_date.isoformat() if b.observation_date else None,
                "freshness": b.freshness.status, "changes": changes_dict(b.changes),
                "alternates": [_state_dict(a) for a in snap.alternates.get(bid, [])],
            } for bid in benchmark_ids() if (b := snap.benchmarks.get(bid))],
            "nominal_curve": _curve_dict(ctx.nominal),
            "nominal_curve_prior": _curve_dict(ctx.nominal_prior),
            "real_curve": _curve_dict(ctx.real),
            "real_curve_prior": _curve_dict(ctx.real_prior),
            "derived": [{
                "benchmark_id": d.spec.benchmark_id, "label": d.spec.label, "kind": d.spec.kind,
                "unit": d.spec.unit, "source": d.source, "value": to_str(d.value, 2) if d.value is not None else None,
                "observation_date": d.observation_date.isoformat() if d.observation_date else None,
                "inputs_pct": {k: to_str(v) for k, v in d.inputs.items()}, "input_series": d.input_series,
                "changes": changes_dict(d.changes), "methodology": d.spec.methodology,
            } for d in snap.derived.values()],
        },
        "cash_alternatives": {
            "capital_usd": to_str(desk.capital_usd, 2),
            "capital_is_hypothetical": True,
            "recorded_personal_balance_usd": to_str(desk.recorded_personal_balance),
            "tax_profile": desk.tax_profile.as_dict(),
            "assumptions": cash_assumptions(desk),
            "fully_taxable_effective_rate_pct": to_str(desk.fully_taxable_rate, 4),
            "primary_benchmark": desk.primary_benchmark.name if desk.primary_benchmark else None,
            "primary_benchmark_source": desk.primary_benchmark.source if desk.primary_benchmark else None,
            "primary_benchmark_tax_equivalent_yield_pct": to_str(desk.tax_equivalent_yield_of_primary, 4)
            if desk.tax_equivalent_yield_of_primary is not None else None,
            "rows": [row_dict(r) for r in desk.rows],
        },
        "research_observations": [o.as_dict() for o in ctx.observations],
        "capital_maturity": ladders.comparison_dict(ctx.capital) if ctx.capital else {"note": ctx.capital_note},
        "fund_research": (frs.report_summary(ctx.funds, ctx.fund_observations or []) if ctx.funds
                          else {"note": ctx.funds_note}),
        "credit_research": ({"series": [cr.state_dict(x) for x in ctx.credit.series.values()],
                             "differentials": [cr.state_dict(x) for x in ctx.credit.differentials.values()],
                             "observations": [cr.observation_dict(o) for o in ctx.credit_observations or []],
                             "limitations": list(cr.LIMITATIONS), "research_only": True}
                            if ctx.credit else {"note": ctx.credit_note}),
        "data_quality": ctx.data_quality,
        "disclaimer": DISCLAIMER,
    }


def _bps(v: str | None) -> str:
    return "—" if v is None else f"{Decimal(v):+.1f}"


def _src(s: str | None) -> str:
    return {"US_TREASURY": "Treasury", "FRED": "FRED"}.get(s or "", s or "—")


def _usd(v: str | None) -> str:
    if v is None:
        return "—"
    q = Decimal(v).quantize(Decimal("0.01"))
    return f"−${-q:,}" if q < 0 else f"${q:,}"


def capital_markdown(cm: dict | None) -> list[str]:
    if not cm:
        return []
    L = ["", "## Capital maturity analysis (hypothetical)", ""]
    if "strategies" not in cm:
        return L + [f"Not included: {cm.get('note')}."]
    L += [f"> {cm['note']}", ""] + [f"- {a}" for a in cm["assumptions"]] + [""]
    L += ["| Strategy | Immediate cash | Liquidity shortfall | WAM incl. cash (days) | Gross income | Est. tax | "
          "After-tax income | After-tax annualized | Variable-rate income | +100 bp MTM |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for st in cm["strategies"]:
        if not st["modeled"]:
            L.append(f"| {st['label']} | {_usd(st['liquidity']['immediately_accessible_usd'])} | — | — | — | — | "
                     f"not modeled: {st['unavailable_reason']} | — | — | — |")
            continue
        inc = st["income"]
        L.append(f"| {st['label']} | {_usd(st['liquidity']['immediately_accessible_usd'])} | "
                 f"{_usd(st['liquidity']['shortfall_usd'])} | {st['weighted_average_maturity_days']['including_cash']} | "
                 f"{_usd(inc['gross_usd'])} | {_usd(inc['estimated_tax_usd'])} | {_usd(inc['after_tax_usd'])} | "
                 f"{Decimal(inc['after_tax_annualized_pct']):.3f}% | {st['reinvestment_exposure']['variable_rate_income_share_pct']}% | "
                 f"{_usd(st['market_value_risk']['mark_to_market_change_plus_100bp_usd'])} |")
    L += ["", "Strategies are not ranked: a higher estimate does not establish suitability. Capital available "
          "without early sales, if rolling stops at each rung's last maturity before the date. Amounts are gross "
          "(pre-tax) and include interest earned by reinvested rolls, so they can exceed the sum of the initial "
          "bills' first-maturity proceeds:", ""]
    modeled = [st for st in cm["strategies"] if st["modeled"]]
    if modeled:
        dates = [a["date"] for a in modeled[0]["capital_availability"]]
        L += ["| Strategy | " + " | ".join(dates) + " |", "|---|" + "---:|" * len(dates)]
        for st in modeled:
            L.append(f"| {st['label']} | " + " | ".join(_usd(a["accessible_if_rolling_stopped_usd"])
                                                        for a in st["capital_availability"]) + " |")
    L += ["", f"Reinvestment scenarios (after-tax income; Treasury shifts apply to purchases on or after "
          f"{cm['reinvestment']['scenario_effective_date']}, initial purchases locked; hypothetical, not forecasts):",
          ""]
    ids = [st["strategy_id"] for st in cm["strategies"]]
    labels = {st["strategy_id"]: st["label"] for st in cm["strategies"]}
    L += ["| Shift | " + " | ".join(labels[i] for i in ids) + " |", "|---:|" + "---:|" * len(ids)]
    for row in cm["scenarios"]:
        by = {r["strategy_id"]: r for r in row["results"]}
        L.append(f"| {row['shift_bps']:+d} bp | " + " | ".join(_usd(by[i]["after_tax_income_usd"]) for i in ids) + " |")
    tc = cm["tax_conventions"]
    L += ["", f"Tax and compounding conventions ({labels.get(tc['strategy_id'], tc['strategy_id'])}):", "",
          "| Convention | Gross income | Est. tax | After-tax income |", "|---|---:|---:|---:|"]
    for r in tc["results"]:
        L.append(f"| {r['description']} | {_usd(r['gross_income_usd'])} | {_usd(r['estimated_tax_usd'])} | "
                 f"{_usd(r['after_tax_income_usd'])} |")
    reqs = [(m, labels[g["strategy_id"]]) for g in cm["requirements"] for m in g["matches"]]
    L += ["", "Capital requirements (configured buckets):", ""]
    if not reqs:
        L.append("No capital buckets with an amount and a date are configured (`fixed-income-lab buckets add`).")
    else:
        L += ["| Strategy | Requirement | Date | Amount | Accessible | Shortfall | Early sale needed |",
              "|---|---|---|---:|---:|---:|---|"]
        for m, lab in reqs:
            L.append(f"| {lab} | {m['name']} | {m['date']} | {_usd(m['amount_usd'])} | "
                     f"{_usd(m['accessible_if_rolling_stopped_usd'])} | {_usd(m['shortfall_usd'])} | "
                     f"{'yes' if m['depends_on_early_liquidation'] else ('not evaluated' if not m['evaluated'] else 'no')} |")
    L += ["", "Limitations: " + " ".join(cm["limitations"])]
    return L


def _pct_or_dash(v: str | None, suffix: str = "%") -> str:
    return "—" if v is None else f"{v}{suffix}"


def funds_markdown(fr_: dict | None) -> list[str]:
    if not fr_:
        return []
    L = ["", "## Fixed-income fund research (research only)", ""]
    if "funds" not in fr_:
        return L + [f"Not included: {fr_.get('note')}."]
    L += ["Published yields keep their conventions (30-day SEC for ETFs, 7-day SEC for money funds). After-tax "
          f"figures use the {fr_['tax_profile_status']} tax profile and only verified fund tax disclosures; a range "
          "means the disclosure is missing. Returns are observed total returns unless marked price return. Funds are "
          "listed by category, not ranked.", "",
          "| Fund | Category | Std. yield (as of) | After-tax yield | Duration | Expense | Below IG/NR | 1y | 3y ann. | "
          "3y max DD | Missing |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in fr_["funds"]:
        y = f"{r['yield_pct']}% ({r['yield_as_of']})" if r["yield_pct"] else "—"
        if r["after_tax_status"] == "estimated" and r["after_tax_yield_pct"]:
            at = f"{r['after_tax_yield_pct']}%"
        elif r["after_tax_status"] == "range" and r["after_tax_low_pct"]:
            at = f"{r['after_tax_low_pct']}–{r['after_tax_high_pct']}% (range)"
        else:
            at = "—"
        kind = " (price)" if r["series_kind"] == "price_return" else ""
        L.append(f"| {r['ticker']} | {r['category']} | {y} | {at} | {_pct_or_dash(r['duration_years'], ' y')} | "
                 f"{_pct_or_dash(r['expense_ratio_pct'])} | {_pct_or_dash(r['below_ig_pct'])} | "
                 f"{_pct_or_dash(r['return_1y_pct'])}{kind} | {_pct_or_dash(r['return_3y_ann_pct'])}{kind} | "
                 f"{_pct_or_dash(r['max_drawdown_3y_pct'])} | {', '.join(r['missing']) or '—'} |")
    if fr_["observations"]:
        L += ["", "### Fund research observations (descriptive, not recommendations)", ""]
        L += [f"- **{o['title']}.** {o['detail']}" for o in fr_["observations"]]
    L += ["", "Fund limitations:", ""] + [f"- {x}" for x in fr_["limitations"]]
    return L


def _num(v: str | None, places: int = 0) -> str:
    return "—" if v is None else f"{Decimal(v):,.{places}f}"


def credit_markdown(c: dict | None) -> list[str]:
    if not c:
        return []
    L = ["", "## Credit market research (research only)", ""]
    if "series" not in c:
        return L + [f"Not included: {c.get('note')}."]
    L += ["Option-adjusted spreads (bps over the spot Treasury curve), effective yields (%), Moody's yields (%) and "
          "nominal yield spreads (bps) are different metrics. Changes are over 1/5/21/63 observations. Percentiles "
          "use the stored sample only; ICE BofA history on FRED covers about 3 years, which is not a full credit "
          "cycle. Data: FRED (ICE BofA, Moody's), licensed for internal use.", "",
          "| Series | Unit | Latest (date) | Δ1 | Δ5 | Δ21 | Δ63 | Percentile | Sample | Freshness |",
          "|---|---|---:|---:|---:|---:|---:|---:|---|---|"]
    for r in c["series"] + c["differentials"]:
        if r["metric"] == "total_return_index":
            continue
        places = 0 if r["unit"] == "bps" else 2
        ch = [_num(x["change"] if r["unit"] == "bps" else (str(Decimal(x["change"]) * 100) if x["change"] else None))
              for x in r["changes"]]
        st = r["statistics"]
        sample = (f"{st['sample_start']} to {st['sample_end']} ({st['observation_count']:,} obs"
                  f"{', short' if st['short_sample'] else ''})") if st else "—"
        latest = f"{_num(r['latest_value'], places)} ({r['latest_date']})" if r["latest_value"] else "—"
        L.append(f"| {r['label']} | {r['unit']} | {latest} | " + " | ".join(ch)
                 + f" | {_num(st['latest_percentile']) if st else '—'} | {sample} | {r['freshness']['status']} |")
    L += ["", "Changes for percent-quoted yields are shown in bps."]
    if c["observations"]:
        L += ["", "### Credit research observations (hypotheses, not signals)", ""]
        for o in c["observations"]:
            L.append(f"- **{o['title']}.** {o['detail']} _Method: {o['methodology']}. Window: {o['window']}. "
                     f"Source: {o['provenance']}. Limits: {o['limitations']}_")
    L += ["", "Credit limitations:", ""] + [f"- {x}" for x in c["limitations"]]
    return L


def render_markdown(rep: dict) -> str:  # noqa: C901 - linear report layout
    L: list[str] = []
    ms, ca, dq = rep["market_summary"], rep["cash_alternatives"], rep["data_quality"]
    L += [f"# Daily Cash & Rates Report — {rep['as_of_observation_date']}", "",
          f"- Market as-of (latest observed curve): **{rep['as_of_observation_date']}** ({_src(rep['as_of_source'])})",
          f"- Generated: {rep['generated_at']}",
          f"- Last successful refresh: {rep['last_successful_refresh']}",
          f"- Tax profile: {ca['tax_profile']['label']} — **{ca['tax_profile']['status']}**", "",
          f"> {rep['disclaimer']}", "", "## Market summary", "",
          f"Treasury par yield benchmarks (percent; changes in bps). Source per row: {ms['source_selection_rule']}.",
          "",
          "| Benchmark | Yield % | Source | Obs. date | Other source | Δ1 obs | Δ5 obs | Δ~1m | Freshness |",
          "|---|---:|---|---|---|---:|---:|---:|---|"]
    by_id = {b["benchmark_id"]: b for b in ms["benchmarks"]}
    order = [s for s in SUMMARY_BENCHMARKS if s in by_id] + [s for s in by_id if s not in SUMMARY_BENCHMARKS]
    for bid in order:
        b = by_id[bid]
        ch = b["changes"]
        alt = "; ".join(f"{_src(a['source'])} {a['value_pct'] or '—'} ({a['observation_date'] or a['freshness']})"
                        for a in b["alternates"]) or "—"
        L.append(f"| {b['label']} | {b['value_pct'] or '—'} | {_src(b['source'])} | {b['observation_date'] or '—'} | "
                 f"{alt} | {_bps(ch['1_observation']['value_bps'])} | {_bps(ch['5_observations']['value_bps'])} | "
                 f"{_bps(ch['approx_1_month']['value_bps'])} | {b['freshness']} |")
    for key, title in (("nominal_curve", "Nominal curve"), ("real_curve", "Real curve")):
        cur, prior = ms[key], ms[key + "_prior"]
        pmap = {p["series_id"]: p["value_pct"] for p in prior["points"]}
        L += ["", f"### {title} ({_src(cur['source'])}): {cur['curve_date']} vs {prior['curve_date']}", "",
              "| Maturity | " + " | ".join(f"{p['maturity_months']}m" for p in cur["points"]) + " |",
              "|---|" + "---:|" * len(cur["points"]),
              f"| {cur['curve_date']} | " + " | ".join(p["value_pct"] or "—" for p in cur["points"]) + " |",
              f"| {prior['curve_date']} | " + " | ".join(pmap.get(p["series_id"]) or "—" for p in cur["points"])
              + " |"]
    L += ["", "### Curve spreads and breakeven inflation proxies", "",
          "| Measure | Value | Unit | Source | Obs. date | Δ1 obs (bps) | Δ5 obs (bps) | Δ~1m (bps) |",
          "|---|---:|---|---|---|---:|---:|---:|"]
    for d in ms["derived"]:
        ch = d["changes"]
        L.append(f"| {d['label']} | {d['value'] or '—'} | {d['unit']} | {_src(d['source'])} | "
                 f"{d['observation_date'] or '—'} | {_bps(ch['1_observation']['value_bps'])} | "
                 f"{_bps(ch['5_observations']['value_bps'])} | {_bps(ch['approx_1_month']['value_bps'])} |")
    L += ["", "Breakeven proxies = nominal minus real par yield on the same date and source; they include inflation "
          "risk and liquidity premia and are not inflation forecasts.", "",
          "## Cash alternatives", ""]
    L += [f"- {a}" for a in ca["assumptions"]]
    L += ["", f"Fully taxable effective rate: {ca['fully_taxable_effective_rate_pct']}%. "
          f"{ca['primary_benchmark']} ({_src(ca['primary_benchmark_source'])}) tax-equivalent yield (fully taxable): "
          f"{ca['primary_benchmark_tax_equivalent_yield_pct'] or '—'}%.", "",
          "| Role | Product / benchmark | Quoted | Convention | Normalized (EAY) | Tax rate | After-tax | "
          f"Income on ${Decimal(ca['capital_usd']):,.0f} | Balance | vs primary (bps) | Break-even | Obs. date | "
          "Status | Rankable |",
          "|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|"]
    role_label = {"government_yield_benchmark": "Benchmark (not executable)", "personal_holding": "Personal holding",
                  "external_comparison": "External comparison", "acceptance_test": "Acceptance test"}
    for r in ca["rows"]:
        name = (f"{r['name']} ({_src(r['source'])} {r['series_id']})" if r["kind"] == "market_benchmark"
                else f"{r['provider']} — {r['name']}")
        status = r["freshness"]["status"] + ("" if r["kind"] == "market_benchmark" else f", {r['verification_status']}")
        L.append(
            f"| {role_label.get(r['role'], r['role'])} | {name} | {r['published_yield_pct']}% | {r['yield_convention']} | "
            f"{fmt(Decimal(r['comparable_annual_yield_pct']), 3) if r['comparable_annual_yield_pct'] else 'n/a'}"
            f"{'' if r['comparability'] == 'exact' else '*'} | {fmt(Decimal(r['effective_tax_rate_pct']), 2)}% | "
            f"{fmt(Decimal(r['after_tax_yield_pct']), 3) if r['after_tax_yield_pct'] else 'n/a'} | "
            f"{'$' + format(Decimal(r['estimated_annual_after_tax_income_usd']), ',') if r['estimated_annual_after_tax_income_usd'] else 'n/a'} | "  # noqa: E501
            f"{'$' + format(Decimal(r['recorded_balance_usd']), ',') if r['recorded_balance_usd'] else '—'} | "
            f"{_bps(r['advantage_vs_primary_benchmark_bps'])} | {r['break_even_yield_vs_primary_benchmark_pct'] or '—'} | "  # noqa: E501
            f"{r['observation_date']} | {status} | {'yes' if r['rankable'] else 'no'} |")
    if not [r for r in ca["rows"] if r["kind"] == "cash_product"]:
        L += ["", "_No manual cash observations entered yet. Add one with `fixed-income-lab cash add`._"]
    L += ["", "\\* annualized estimate (not an exact like-for-like comparison).", "", "Calculations:", ""]
    for r in ca["rows"]:
        name = r["name"] if r["kind"] == "market_benchmark" else f"{r['provider']} {r['name']}"
        line = (f"- **{name}**: normalize {r['normalization_formula']}; tax rate {r['tax_rate_formula']}; "
                f"after-tax {r['after_tax_formula']}")
        if r["kind"] == "market_benchmark" and r["quoted_basis_after_tax_pct"]:
            line += (f" (on the quoted bond-equivalent basis without compounding: {r['published_yield_pct']}% × "
                     f"(1 − rate) = {fmt(Decimal(r['quoted_basis_after_tax_pct']), 4)}%)")
        notes = r["caveats"][1:] if r["kind"] == "market_benchmark" else r["caveats"]
        notes = notes + [f"not rankable: {x}" for x in r["not_rankable_reasons"]]
        if notes:
            line += ". " + "; ".join(notes)
        L.append(line)
    L += ["", "Limitations: par yield benchmarks are not executable quotes. Bank deposits, sweep programs and money "
          "market funds have different protections (MMFs are not FDIC-insured). Fund state/local exemption depends "
          "on the fund's holdings and your jurisdiction's rules — unknown treatment is computed as fully taxable.", "",
          "## Research observations", "",
          "Descriptive observations from configurable thresholds — not trading signals.", ""]
    triggered = [o for o in rep["research_observations"] if o["triggered"]]
    if not triggered:
        L.append("_No thresholds crossed._")
    for o in triggered:
        L += [f"### {o['title']}", "",
              f"- Value: **{o['metric_value']} {o['metric_unit']}** (threshold {o['threshold']})",
              f"- Detected: {o['detected_at']}",
              f"- Methodology: {o['methodology']}",
              f"- Supporting observations: {o['supporting_observations']}",
              f"- Data freshness: {[f['status'] + ' (' + str(f['latest_observation_date']) + ')' for f in o['data_freshness']]}",  # noqa: E501
              f"- Assumptions: {'; '.join(o['assumptions'])}",
              f"- Limitations: {'; '.join(o['limitations'])}", ""]
    L += ["", "Checks evaluated without crossing a threshold:", ""]
    for o in rep["research_observations"]:
        if not o["triggered"]:
            status = (f"{o['metric_value']} {o['metric_unit']}" if o["evaluated"]
                      else f"not evaluated — {o['not_evaluated_reason']}")
            L.append(f"- {o['title']}: {status} (threshold {o['threshold']})")
    sc = dq["source_comparison"]
    L += capital_markdown(rep.get("capital_maturity"))
    L += funds_markdown(rep.get("fund_research"))
    L += credit_markdown(rep.get("credit_research"))
    L += ["", "## Data quality", "", "| Source | Latest observation | Latest successful ingestion | Current series | "
          "Failed series |", "|---|---|---|---:|---|"]
    for s in dq["sources"]:
        L.append(f"| {s['label']} | {s['latest_observation_date'] or '—'} | {s['latest_successful_ingestion'] or '—'} | "
                 f"{s['series_current']}/{s['series_total']} | {', '.join(s['failed_series']) or 'none'} |")
    L += ["", f"- Source selection: {dq['source_selection_rule']}.",
          f"- Treasury vs FRED: {sc['overlapping_observations']} overlapping observations, "
          f"{sc['differing_observations']} differ (max {sc['max_abs_diff_bps'] or '0'} bps).",
          f"- Observed by Treasury but not yet by FRED (last {sc['treasury_only_window_days']} days): "
          f"{len(sc['treasury_only_recent'])} — normally FRED publication lag.",
          f"- Missing / unavailable series: {', '.join(dq['missing_series']) or 'none'}",
          f"- Stale series: {', '.join(dq['stale_series']) or 'none'}",
          f"- Source failures (latest run): "
          f"{'; '.join(f['series_id'] + ': ' + str(f['error']) for f in dq['source_failures']) or 'none'}",
          f"- Manual inputs requiring update: "
          f"{'; '.join(m['provider'] + ' ' + m['product'] + ' (' + m['detail'] + ')' for m in dq['manual_inputs_requiring_update']) or 'none'}",  # noqa: E501
          ""]
    if sc["recent_differences"]:
        L += ["Recent Treasury vs FRED differences:", "", "| Benchmark | Date | Treasury | FRED | Diff (bps) |",
              "|---|---|---:|---:|---:|"]
        L += [f"| {d['benchmark_id']} | {d['observation_date']} | {d['us_treasury_pct']} | {d['fred_pct']} | "
              f"{d['diff_bps']} |" for d in sc["recent_differences"][:10]]
        L.append("")
    L += ["| Series | Source | Availability | Freshness | Latest obs. | First obs. | Observed | Blank rows | Last run |",
          "|---|---|---|---|---|---|---:|---:|---|"]
    for s in dq["series"]:
        run = s["last_run"] or {}
        L.append(f"| {s['series_id']} | {_src(s['source'])} | {s['availability']} | {s['freshness']['status']} | "
                 f"{s['latest_observation_date'] or '—'} | {s['first_observation_date'] or '—'} | "
                 f"{s['observed_count']} | {s['missing_value_rows']} | {run.get('status', '—')} |")
    L += ["", "Coverage limitations:", ""] + [f"- {c}" for c in dq["coverage_limitations"]]
    return "\n".join(L) + "\n"


def write_report(ctx: ResearchContext, settings: Settings) -> tuple[Path, Path]:
    rep = report_dict(ctx)
    as_of = rep["as_of_observation_date"]
    if not as_of:
        raise RuntimeError("no Treasury observations stored; run `fixed-income-lab backfill` first")
    base = settings.reports_dir / "daily"
    md, js = base / f"{as_of}.md", base / f"{as_of}.json"
    atomic_write_json(js, rep)
    atomic_write_text(md, render_markdown(rep))
    return md, js


def list_reports(settings: Settings) -> list[str]:
    base = settings.reports_dir / "daily"
    if not base.exists():
        return []
    return sorted((p.stem for p in base.glob("*.json")), reverse=True)
