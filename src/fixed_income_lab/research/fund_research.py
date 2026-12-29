"""Fixed-Income Fund Research Desk: per-fund views, comparisons, rate scenarios and descriptive observations.

Nothing here ranks funds or recommends a purchase. Published yields keep their conventions; after-tax figures are
given only where the tax inputs are specified (otherwise bounds); duration scenarios use the fund's PUBLISHED duration
with its published type; modeled Treasury strategies stay separate from observed fund performance.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from fixed_income_lab.config import Settings, TaxProfile
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import fund_performance as fp
from fixed_income_lab.research import funds as fd
from fixed_income_lab.research.cash import CashDesk, ComparisonRow
from fixed_income_lab.research.fund_models import modeled_series
from fixed_income_lab.research.fund_tax import FundTax, after_tax, fund_tax

HUNDRED = Decimal(100)
GROWTH_LABEL = "Issuer growth of hypothetical $10,000 (distributions reinvested, fund expenses deducted)"
NO_MATURITY = ("A bond fund has no maturity date: its holdings are continually replaced, and shareholders are not "
               "guaranteed to recover their principal on any future date.")
PARALLEL = ("Parallel-shift estimate: every yield moves by the same amount at once. Real curves twist and steepen, "
            "and duration itself changes as yields move; convexity is not applied because the published convexity "
            "scale is not documented on the issuer page.")

CATEGORY_RISKS: dict[str, tuple[str, ...]] = {
    "treasury_bill": ("Very short duration: price moves little with rates.",
                      "Income resets within weeks when bill yields change (reinvestment risk)."),
    "floating_rate_treasury": ("Holds floating-rate Treasury notes whose coupons reset weekly with 13-week bill "
                               "auctions: published duration is near zero.",
                               "Income falls quickly if bill yields fall."),
    "short_treasury": ("Interest-rate risk scales with duration; holdings carry US government credit.",),
    "intermediate_treasury": ("Interest-rate risk scales with duration; holdings carry US government credit.",),
    "long_treasury": ("Long duration: large price swings for moderate yield changes; holdings carry US government "
                      "credit.",),
    "tips": ("Duration is to REAL yields; breakeven inflation changes add to or offset nominal-rate moves.",
             "The 30-day SEC yield of a TIPS fund includes recent inflation accruals and swings with CPI; it is not "
             "comparable to a nominal fund's SEC yield.",
             "Inflation adjustments are federally taxable income."),
    "aggregate": ("Mix of Treasuries, agency mortgage-backed securities (prepayment risk, negative convexity) and "
                  "corporate bonds: credit spreads matter as well as Treasury yields.",),
    "ig_corporate": ("Credit spread risk is separate from rate risk: spreads widen in stress and can add losses "
                     "beyond the duration estimate (not modeled here).",
                     "Published yield differences versus Treasury funds are not option-adjusted spreads."),
    "high_yield": ("Material default and credit spread risk; prices tend to fall with equities in stress, and the "
                   "duration estimate understates downside in a credit sell-off (spreads not modeled here).",
                   "Published yield differences versus Treasury funds are not option-adjusted spreads or expected "
                   "returns."),
    "municipal": ("Municipal yields do not move one-for-one with Treasury yields; liquidity can be thinner.",
                  "Tax treatment depends on the fund's holdings and distribution composition and on your state."),
    "money_market": ("Seeks a stable $1.00 NAV; this is not guaranteed and the fund is not FDIC insured.",
                     "Government money funds may impose liquidity fees only if their board decides; prime funds can "
                     "be subject to liquidity fees in stress."),
    "equity_reference": ("Equity reference only, not a fixed-income fund.",),
}


def liquidity_text(fund: fd.FundConfig, obs: dict[str, fd.Obs]) -> str:
    if fund.is_money_market:
        return ("Redeemed at NAV; settlement timing depends on the platform (often same or next business day). "
                "No exchange trading.")
    parts = ["Exchange-traded: bought and sold intraday at market price, which can differ from NAV."]
    if "median_bid_ask_spread_pct" in obs:
        parts.append(f"30-day median bid/ask spread {obs['median_bid_ask_spread_pct'].value}%.")
    if "premium_discount_pct" in obs:
        o = obs["premium_discount_pct"]
        parts.append(f"Premium/discount {Decimal(o.value).quantize(Decimal('0.001'))}% on {o.as_of}.")
    if "aum_usd" in obs:
        aum = obs["aum_usd"]
        parts.append(f"Net assets ${Decimal(aum.value) / Decimal(1_000_000_000):.1f}bn ({aum.as_of}).")
    return " ".join(parts)


def below_investment_grade(rows: list[tuple[str, Decimal]]) -> Decimal | None:
    if not rows:
        return None
    total = Decimal(0)
    for label, w in rows:
        lab = label.upper().replace(" RATED", "").strip()
        if lab.startswith("BBB") or lab.startswith("BAA") or lab.startswith(("AAA", "AA", "A ")) or lab == "A":
            continue
        if lab.startswith(("CASH",)):
            continue
        if lab.startswith(("BB", "B", "CCC", "CC", "C", "D", "NOT", "NR", "BA", "CA")):
            total += w
    return total


# ------------------------------------------------------------------------------------------------ fund views

@dataclass
class Scenario:
    shift_bps: int
    price_change_pct: Decimal


@dataclass
class FundView:
    fund: fd.FundConfig
    obs: dict[str, fd.Obs]
    quality: fd.FundQuality
    yield_obs: fd.Obs | None
    yield_normalized: cv.Normalized | None
    duration: fd.Obs | None
    expense: fd.Obs | None
    credit_as_of: date | None
    credit: list[tuple[str, Decimal]]
    below_ig_pct: Decimal | None
    tax: FundTax
    after_tax_estimate: Decimal | None
    after_tax_low: Decimal | None
    after_tax_high: Decimal | None
    series: fp.Series | None  # performance series (total return preferred)
    trailing: list[fp.PeriodReturn]
    volatility_3y: Decimal | None
    volatility_all: Decimal | None
    drawdown: fp.Drawdown | None
    drawdown_3y: fp.Drawdown | None
    scenarios: list[Scenario]
    risks: tuple[str, ...]
    liquidity: str
    distributions_12m: Decimal | None
    last_distribution: fd.DistributionRow | None
    performance_notes: list[str] = field(default_factory=list)

    @property
    def ticker(self) -> str:
        return self.fund.ticker

    @property
    def name(self) -> str:
        return self.obs["name"].value if "name" in self.obs else self.fund.name

    def official_returns(self) -> list[fd.Obs]:
        return [self.obs[k] for k in fd.FIELDS if k.startswith("official_return_") and k in self.obs]

    def income_on(self, capital: Decimal) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
        """(after-tax estimate, low, high) annual income on `capital` at the normalized standardized yield."""
        def inc(v: Decimal | None) -> Decimal | None:
            return None if v is None else (capital * v / HUNDRED).quantize(Decimal("0.01"))
        return inc(self.after_tax_estimate), inc(self.after_tax_low), inc(self.after_tax_high)


def performance_series(conn: sqlite3.Connection, fund: fd.FundConfig, obs: dict[str, fd.Obs]
                       ) -> tuple[fp.Series | None, list[str]]:
    inception = date.fromisoformat(obs["inception_date"].value) if "inception_date" in obs else None
    notes: list[str] = []
    idx = fd.return_index(conn, fund.ticker)
    if idx and len(idx.points) > 1:
        if inception and idx.points[0][0] < inception:
            notes.append(f"The issuer series starts with its $10,000 base on {idx.points[0][0]}, the month-end before "
                         f"inception ({inception}); periods starting before inception are not evaluated.")
        s = fp.make_series(fund.ticker, GROWTH_LABEL, "total_return", idx.points,
                           f"{idx.source} ({idx.source_reference})", "Observed issuer total-return series.", inception)
        return s, notes
    px = fd.prices(conn, fund.ticker, "nav")
    if px and len(px.points) > 1:
        pts = list(px.points)
        jumps = fp.discontinuities(pts)
        if jumps:
            cut = jumps[-1][0]
            notes.append("NAV history has unexplained one-day moves (" + ", ".join(
                f"{d} {(r * HUNDRED):+.2f}%" for d, r in jumps) + "), probably unadjusted share splits; price-return "
                f"analysis starts on {cut}.")
            pts = [p for p in pts if p[0] >= cut]
            inception = max(inception, cut) if inception else cut
        dists = fd.distributions(conn, fund.ticker)
        if dists and not jumps:
            tr, tnotes = fp.total_return_index(pts, dists)
            notes += tnotes
            s = fp.make_series(fund.ticker, "Total return constructed from NAV and distributions (reinvested at "
                               "ex-date NAV)", "total_return", tr, px.source, "Constructed total return.", inception)
            return s, notes
        notes.append("Only NAV history is available from this source (no distribution history): figures are PRICE "
                     "returns and exclude income. See the official total returns published by the issuer.")
        s = fp.make_series(fund.ticker, "NAV price return (excludes distributions)", "price_return", pts,
                           f"{px.source} ({px.source_reference})", "Observed NAV; price return only.", inception)
        return s, notes
    return None, notes


def build_view(conn: sqlite3.Connection, fund: fd.FundConfig, profile: TaxProfile, today: date,
               settings: Settings) -> FundView:
    obs = fd.latest_observations(conn, fund.ticker)
    fs = settings.funds
    quality = fd.fund_quality(conn, fund, obs, today, fs.characteristics_stale_after_days,
                              fs.price_stale_after_business_days)
    y = fd.primary_yield(fund, obs)
    norm = cv.normalize(Decimal(y.value), y.convention) if y and y.convention else None
    tax = fund_tax(fund, profile)
    est, low, high = after_tax(norm.value if norm and norm.usable else None, tax)
    dur = fd.duration_observation(obs)
    credit_as_of, credit, _ = fd.latest_breakdown(conn, fund.ticker, "credit_quality")
    series, notes = performance_series(conn, fund, obs)
    trailing, v3, vall, dd, dd3 = [], None, None, None, None
    if series:
        trailing = fp.trailing_returns(series)
        since = series.inception if series.inception and series.inception > series.points[0][0] else None
        vall = fp.volatility(series.points, series.frequency, since)
        three = fp.shift_months(series.last, -36)
        if three >= series.first_valid:
            pts3 = fp.window(series, three, None)
            v3, dd3 = fp.volatility(pts3, series.frequency), fp.max_drawdown(pts3)
        dd = fp.max_drawdown(series.points)
    scen = ([Scenario(b, -Decimal(dur.value) * Decimal(b) / HUNDRED) for b in fs.scenario_shifts_bps]
            if dur is not None and not fund.is_money_market and fund.is_fixed_income else [])
    dists = fd.distributions(conn, fund.ticker)
    d12 = None
    if dists:
        cutoff = fp.shift_months(today, -12)
        d12 = sum((d.total for d in dists if cutoff < d.ex_date <= today), Decimal(0))
    return FundView(
        fund=fund, obs=obs, quality=quality, yield_obs=y, yield_normalized=norm, duration=dur,
        expense=obs.get("expense_ratio_pct") or obs.get("net_expense_ratio_pct"), credit_as_of=credit_as_of,
        credit=credit, below_ig_pct=below_investment_grade(credit) if credit else None, tax=tax,
        after_tax_estimate=est, after_tax_low=low, after_tax_high=high, series=series, trailing=trailing,
        volatility_3y=v3, volatility_all=vall, drawdown=dd, drawdown_3y=dd3, scenarios=scen,
        risks=CATEGORY_RISKS.get(fund.category, ()) + ((NO_MATURITY,) if fund.instrument_type == "etf"
                                                       and fund.is_fixed_income else ()),
        liquidity=liquidity_text(fund, obs), distributions_12m=d12, last_distribution=dists[-1] if dists else None,
        performance_notes=notes)


@dataclass
class FundDesk:
    as_of: date
    universe: fd.Universe
    views: dict[str, FundView]
    modeled: dict[str, fp.Series]
    cash: CashDesk | None
    profile: TaxProfile
    capital: Decimal

    def by_category(self) -> list[tuple[str, list[FundView]]]:
        out = []
        for cat, label in fd.CATEGORIES.items():
            vs = [v for v in self.views.values() if v.fund.category == cat]
            if vs:
                out.append((label, vs))
        return out

    def alternatives(self) -> list[ComparisonRow]:
        """Cash products and the primary direct-Treasury benchmark from the Cash Desk."""
        if self.cash is None:
            return []
        rows = [self.cash.primary_benchmark] if self.cash.primary_benchmark else []
        return rows + list(self.cash.products)


def build_desk(conn: sqlite3.Connection, settings: Settings, today: date, cash: CashDesk | None = None,
               with_modeled: bool = True) -> FundDesk:
    universe = fd.load_universe(settings.root, settings.funds.universe_path)
    views = {f.ticker: build_view(conn, f, settings.tax_profile, today, settings) for f in universe.enabled()}
    modeled = {}
    if with_modeled:
        for m in universe.modeled:
            s = modeled_series(conn, m)
            if s is not None:
                modeled[m.key] = s
    return FundDesk(today, universe, views, modeled, cash, settings.tax_profile, settings.default_capital_usd)


# -------------------------------------------------------------------------------------------- comparison

@dataclass
class Comparison:
    series: list[fp.Series]
    aligned: fp.Aligned | None
    stats: dict[str, fp.RangeStats | None]
    missing: list[str]
    mixed_kinds: bool


def compare(desk: FundDesk, keys: list[str], start: date | None = None, end: date | None = None) -> Comparison:
    series: list[fp.Series] = []
    missing = []
    for k in keys:
        s = desk.views[k].series if k in desk.views else desk.modeled.get(k)
        if s is None:
            missing.append(k)
        else:
            series.append(s)
    aligned = fp.align(series, start, end) if series else None
    stats: dict[str, fp.RangeStats | None] = {}
    if aligned:
        # Statistics on the aligned common-frequency series, so every row is measured the same way.
        for s in series:
            pts = list(zip(aligned.dates, aligned.growth[s.key], strict=True))
            common = fp.Series(s.key, s.label, s.kind, aligned.frequency, tuple(pts), s.source)  # type: ignore[arg-type]
            stats[s.key] = fp.range_stats(common, aligned.start, aligned.end)
    kinds = {s.kind for s in series}
    return Comparison(series, aligned, stats, missing, len(kinds) > 1)


# -------------------------------------------------------------------------------------- research observations

@dataclass
class FundObservation:
    kind: str
    ticker: str
    title: str
    detail: str
    supporting: list[str]


def research_observations(conn: sqlite3.Connection, desk: FundDesk, settings: Settings) -> list[FundObservation]:
    fs = settings.funds
    out: list[FundObservation] = []
    for v in desk.views.values():
        t = v.ticker
        y = v.yield_obs
        if y is not None:
            hist = fd.observation_history(conn, t, y.field)
            if len(hist) >= 2:
                a, b = hist[-2], hist[-1]
                chg = (Decimal(b.value) - Decimal(a.value)) * HUNDRED
                if abs(chg) >= fs.yield_change_bps:
                    out.append(FundObservation("yield_change", t, f"{t} {y.spec.label} moved {chg:+.0f} bps",
                               f"{a.value}% ({a.as_of}) → {b.value}% ({b.as_of}); threshold {fs.yield_change_bps} "
                               "bps. Published yields change with holdings and expenses; not a forecast.",
                               [f"{a.source} {a.as_of}", f"{b.source} {b.as_of}"]))
        if v.duration is not None:
            hist = fd.observation_history(conn, t, v.duration.field)
            if len(hist) >= 2:
                a, b = hist[-2], hist[-1]
                chg = Decimal(b.value) - Decimal(a.value)
                if abs(chg) >= fs.duration_change_years:
                    out.append(FundObservation("duration_change", t, f"{t} published duration changed {chg:+.2f} y",
                               f"{a.value} ({a.as_of}) → {b.value} ({b.as_of}); threshold {fs.duration_change_years} "
                               "years.", [f"{b.source} {b.as_of}"]))
        if v.series is not None and v.drawdown_3y is not None and v.fund.is_fixed_income:
            dd = v.drawdown_3y
            if -dd.depth_pct >= fs.drawdown_alert_pct or -dd.current_pct >= fs.drawdown_alert_pct:
                rec = f"recovered {dd.recovery_date}" if dd.recovery_date else "not recovered"
                out.append(FundObservation(
                    "drawdown", t, f"{t} 3-year maximum drawdown {dd.depth_pct:.1f}% ({v.series.kind_label})",
                    f"Peak {dd.peak_date}, trough {dd.trough_date}, {rec}; currently {dd.current_pct:.1f}% below "
                    f"its peak. Threshold {fs.drawdown_alert_pct}%. {v.series.frequency} data.",
                    [v.series.source]))
        if v.quality.characteristics is not None and v.quality.characteristics.status == fr.STALE:
            out.append(FundObservation("stale", t, f"{t} fund characteristics are stale",
                                       v.quality.characteristics.detail, []))
    no_yield = [v.ticker for v in desk.views.values() if v.yield_obs is None and v.fund.is_fixed_income]
    if no_yield:
        out.append(FundObservation(
            "missing", ",".join(no_yield), f"{len(no_yield)} funds have no standardized yield observation",
            f"{', '.join(no_yield)}: no automated source in this release; enter a published yield with its source "
            "(`fixed-income-lab funds observe` or the fund page) to include them.", []))
    no_tax = [v.ticker for v in desk.views.values() if v.tax.status == "range"]
    if no_tax:
        out.append(FundObservation(
            "missing_tax", ",".join(no_tax), f"{len(no_tax)} funds lack a verified tax disclosure",
            f"{', '.join(no_tax)}: no verified US-obligation share (Treasury and government money funds) or exempt-"
            "interest shares (municipal funds) is configured, so only after-tax bounds are shown. Add the fund's "
            "annual tax disclosure in config/funds.toml.", []))
    for a, b in fs.yield_pairs:
        va, vb = desk.views.get(a), desk.views.get(b)
        if not (va and vb and va.yield_obs and vb.yield_obs):
            continue
        if va.yield_obs.field != vb.yield_obs.field:
            continue
        diff = (Decimal(va.yield_obs.value) - Decimal(vb.yield_obs.value)) * HUNDRED
        da, db = va.duration, vb.duration
        dur = (f" Published durations: {a} {Decimal(da.value):.2f} y, {b} {Decimal(db.value):.2f} y."
               if da and db else "")
        out.append(FundObservation(
            "yield_difference", f"{a}-{b}", f"{a} − {b} published {va.yield_obs.spec.label}: {diff:+.0f} bps",
            f"{a} {va.yield_obs.value}% ({va.yield_obs.as_of}) vs {b} {vb.yield_obs.value}% ({vb.yield_obs.as_of})."
            f"{dur} A difference between two funds' published yields reflects credit, duration, structure and "
            "expenses together; it is NOT an option-adjusted credit spread and not an expected return.",
            [va.yield_obs.source_reference, vb.yield_obs.source_reference]))
    if fd.conflict_count(conn):
        out.append(FundObservation("conflicts", "*", "Fund data revisions logged",
                                   f"{fd.conflict_count(conn)} re-received values differed from stored ones; both are "
                                   "kept (see fund_conflicts).", []))
    return out


LIMITATIONS = (
    "Fund data come from manual entries and CSV imports with their stated source; missing fields stay missing.",
    "Month-end return series understate intra-month volatility and drawdowns.",
    "A price series without distributions is a price return, never a total return; unadjusted share splits are "
    "detected and the series restarts after them.",
    "Rate scenarios are first-order duration estimates for parallel shifts; credit spreads, curve shape, convexity "
    "and liquidity are not modeled.",
    "After-tax figures use the illustrative marginal-rate profile and only verified fund tax disclosures; otherwise "
    "bounds are shown.",
    "Modeled Treasury strategies are built from par yields under stated assumptions and are not observed returns.",
    "Research only: no fund is ranked, recommended or acquisition-eligible.",
)


# -------------------------------------------------------------------------------------------- serialization

def _s(v: Decimal | None, places: int | None = None) -> str | None:
    if v is None:
        return None
    return str(v.quantize(Decimal(1).scaleb(-places))) if places is not None else str(v)


def _obs_dict(o: fd.Obs) -> dict:
    return {"field": o.field, "label": o.spec.label, "value": o.value, "unit": o.spec.unit,
            "as_of_date": o.as_of.isoformat(), "convention": o.convention, "published_label": o.label,
            "source": o.source, "source_reference": o.source_reference, "verification_status": o.verification}


def _dd(d: fp.Drawdown | None) -> dict | None:
    if d is None:
        return None
    return {"depth_pct": _s(d.depth_pct, 4), "peak_date": d.peak_date.isoformat(),
            "trough_date": d.trough_date.isoformat(),
            "recovery_date": d.recovery_date.isoformat() if d.recovery_date else None,
            "current_from_peak_pct": _s(d.current_pct, 4)}


def _trailing(rows: list[fp.PeriodReturn]) -> list[dict]:
    return [{"period": r.key, "label": r.label, "start_date": r.start.isoformat(), "end_date": r.end.isoformat(),
             "total_return_pct": _s(r.total_pct, 4), "annualized_pct": _s(r.annualized_pct, 4), "status": r.status,
             "note": r.note} for r in rows]


def view_dict(v: FundView) -> dict:
    f, s = v.fund, v.series
    yld = None
    if v.yield_obs is not None:
        n = v.yield_normalized
        yld = {"field": v.yield_obs.field, "value_pct": v.yield_obs.value, "convention": v.yield_obs.convention,
               "convention_label": cv.CONVENTIONS.get(v.yield_obs.convention or "", ""),
               "as_of_date": v.yield_obs.as_of.isoformat(), "source_reference": v.yield_obs.source_reference,
               "verification_status": v.yield_obs.verification,
               "comparable_effective_annual_pct": _s(n.value, 4) if n and n.usable else None,
               "comparability": n.comparability if n else cv.UNSUPPORTED, "conversion": n.formula if n else "",
               "note": n.note if n else ""}
    perf = None
    if s is not None:
        perf = {"series_kind": s.kind, "series_label": s.label, "frequency": s.frequency,
                "first_date": s.points[0][0].isoformat(), "last_date": s.last.isoformat(),
                "inception_date": s.inception.isoformat() if s.inception else None, "source": s.source,
                "trailing": _trailing(v.trailing), "volatility_3y_pct": _s(v.volatility_3y, 4),
                "volatility_full_history_pct": _s(v.volatility_all, 4), "max_drawdown_full_history": _dd(v.drawdown),
                "max_drawdown_3y": _dd(v.drawdown_3y), "notes": v.performance_notes}
    return {
        "ticker": f.ticker, "name": v.name, "configured_name": f.name, "issuer": f.issuer,
        "instrument_type": f.instrument_type, "category": f.category, "category_label": f.category_label,
        "data_adapter": f.adapter, "issuer_url": f.url,
        "identity_verified_from_issuer": False,  # no automated issuer source in this distribution
        "research_only": True, "acquisition_eligible": False,
        "characteristics": [_obs_dict(o) for o in v.obs.values() if not o.field.startswith("official_return_")],
        "standardized_yield": yld,
        "duration": None if v.duration is None else {
            "type": v.duration.spec.label, "field": v.duration.field, "years": v.duration.value,
            "as_of_date": v.duration.as_of.isoformat(), "published_label": v.duration.label,
            "source_reference": v.duration.source_reference},
        "expense_ratio_pct": v.expense.value if v.expense else None,
        "credit_quality": None if not v.credit else {
            "as_of_date": v.credit_as_of.isoformat() if v.credit_as_of else None,
            "breakdown": [{"label": lab, "weight_pct": str(w)} for lab, w in v.credit],
            "below_investment_grade_or_not_rated_pct": _s(v.below_ig_pct)},
        "tax": {"tax_character": f.tax_character, "status": v.tax.status,
                "effective_rate_pct": _s(v.tax.rate, 4), "least_taxed_rate_pct": _s(v.tax.low_rate, 4),
                "most_taxed_rate_pct": _s(v.tax.high_rate, 4), "after_tax_yield_pct": _s(v.after_tax_estimate, 4),
                "after_tax_yield_low_pct": _s(v.after_tax_low, 4), "after_tax_yield_high_pct": _s(v.after_tax_high, 4),
                "basis": v.tax.basis, "formula": v.tax.formula, "notes": [n for n in v.tax.notes if n]},
        "performance": perf,
        "official_returns": [_obs_dict(o) for o in v.official_returns()],
        "rate_scenarios": None if not v.scenarios else {
            "method": "estimated price change % ≈ −duration × yield change (percentage points); parallel shift; "
                      "first order", "duration_years": v.duration.value if v.duration else None,
            "duration_type": v.duration.spec.label if v.duration else None,
            "rows": [{"shift_bps": x.shift_bps, "estimated_price_change_pct": _s(x.price_change_pct, 4)}
                     for x in v.scenarios]},
        "distributions_trailing_12m_per_share": _s(v.distributions_12m),
        "risks": list(v.risks), "liquidity": v.liquidity,
        "data_quality": {
            "characteristics_freshness": v.quality.characteristics.as_dict() if v.quality.characteristics else None,
            "history_freshness": v.quality.history.as_dict() if v.quality.history else None,
            "history_kind": v.quality.history_kind, "missing": list(v.quality.missing),
            "conflicts": v.quality.conflicts},
    }


def desk_dict(desk: FundDesk, observations: list[FundObservation]) -> dict:
    modeled = [{"key": s.key, "label": s.label, "assumptions": s.note, "source": s.source, "frequency": s.frequency,
                "first_date": s.points[0][0].isoformat(), "last_date": s.last.isoformat(),
                "trailing": _trailing(fp.trailing_returns(s)), "modeled": True}
               for s in desk.modeled.values()]
    alts = []
    for r in desk.alternatives():
        alts.append({"name": r.name if r.kind == "market_benchmark" else f"{r.provider} {r.name}",
                     "kind": r.kind, "published_yield_pct": _s(r.published_yield),
                     "yield_convention": r.yield_convention,
                     "comparable_effective_annual_pct": _s(r.comparable.value, 4) if r.comparable.usable else None,
                     "comparability": r.comparable.comparability,
                     "effective_tax_rate_pct": _s(r.effective_tax_rate, 4),
                     "after_tax_yield_pct": _s(r.after_tax_yield, 4),
                     "observation_date": r.observation_date.isoformat() if r.observation_date else None,
                     "verification_status": r.verification_status if r.kind == "cash_product" else "official_source",
                     "source_reference": r.source_reference or ""})
    return {
        "as_of_date": desk.as_of.isoformat(),
        "capital_usd_hypothetical": str(desk.capital),
        "tax_profile_status": desk.profile.status,
        "research_only": True, "acquisition_eligible": False, "ranked": False,
        "funds": [view_dict(v) for v in desk.views.values()],
        "modeled_treasury_strategies": modeled,
        "cash_and_treasury_alternatives": alts,
        "observations": [{"kind": o.kind, "subject": o.ticker, "title": o.title, "detail": o.detail,
                          "supporting": o.supporting} for o in observations],
        "limitations": list(LIMITATIONS),
    }


def _period(v: FundView, key: str) -> str | None:
    for r in v.trailing:
        if r.key == key:
            return _s(r.annualized_pct if r.annualized_pct is not None else r.total_pct, 2)
    return None


def report_summary(desk: FundDesk, observations: list[FundObservation]) -> dict:
    """Compact per-fund rows for the daily report (the full detail is in fund_research.v1.json)."""
    rows = []
    for v in desk.views.values():
        y = v.yield_obs
        rows.append({
            "ticker": v.ticker, "category": v.fund.category_label,
            "yield_pct": y.value if y else None, "yield_label": y.spec.label if y else None,
            "yield_as_of": y.as_of.isoformat() if y else None,
            "after_tax_status": v.tax.status, "after_tax_yield_pct": _s(v.after_tax_estimate, 2),
            "after_tax_low_pct": _s(v.after_tax_low, 2), "after_tax_high_pct": _s(v.after_tax_high, 2),
            "duration_years": v.duration.value if v.duration else None,
            "duration_type": v.duration.spec.label if v.duration else None,
            "expense_ratio_pct": v.expense.value if v.expense else None,
            "below_ig_pct": _s(v.below_ig_pct, 1),
            "series_kind": v.series.kind if v.series else None,
            "return_1y_pct": _period(v, "1y"), "return_3y_ann_pct": _period(v, "3y"),
            "max_drawdown_3y_pct": _s(v.drawdown_3y.depth_pct, 1) if v.drawdown_3y else None,
            "missing": list(v.quality.missing)})
    return {"as_of_date": desk.as_of.isoformat(), "tax_profile_status": desk.profile.status, "funds": rows,
            "observations": [{"kind": o.kind, "subject": o.ticker, "title": o.title, "detail": o.detail}
                             for o in observations],
            "limitations": list(LIMITATIONS), "research_only": True}
