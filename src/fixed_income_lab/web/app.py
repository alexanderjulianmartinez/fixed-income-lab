"""Local web application: Overview, Cash Desk, Research. Formats only; all calculations live in the library."""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote, urlsplit

import markdown as md
import plotly.graph_objects as go
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from plotly.offline import get_plotlyjs
from pydantic import ValidationError

from fixed_income_lab import __version__
from fixed_income_lab.config import TaxProfile, load_settings
from fixed_income_lab.decimals import fmt
from fixed_income_lab.market import credit_series as cs
from fixed_income_lab.market import curves
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.benchmarks import build_snapshot
from fixed_income_lab.market.series import NOMINAL, REAL, SOURCE_LABELS, benchmark_ids
from fixed_income_lab.reports.daily import build_context, list_reports
from fixed_income_lab.research import buckets as bk
from fixed_income_lab.research import cash as cash_mod
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import fund_performance as fp
from fixed_income_lab.research import fund_research as frs
from fixed_income_lab.research import funds as fd
from fixed_income_lab.research import ladders as lad
from fixed_income_lab.storage import db
from fixed_income_lab.valuation import bonds

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(fmt=fmt, version=__version__, CATEGORIES=cash_mod.CATEGORIES,
                             CONVENTIONS=cv.CONVENTIONS, CASH_CONVENTIONS=cv.CASH_INPUT_CONVENTIONS,
                             INSURANCE=cash_mod.INSURANCE, ROLES=cash_mod.ROLES,
                             VERIFICATION=cash_mod.VERIFICATION, SOURCE_LABELS=SOURCE_LABELS)


def _bps(v: Decimal | None) -> str:
    return "—" if v is None else f"{v:+.1f}"


templates.env.globals["bps"] = _bps


def _usd(v: Decimal | None, signed: bool = False) -> str:
    """Display only: $1,234.56, −$37.52, +$80.62."""
    if v is None:
        return "—"
    q = v.quantize(Decimal("0.01"))
    if q == 0:
        return "$0.00"
    sign = "−" if q < 0 else ("+" if signed else "")
    return f"{sign}${abs(q):,}"


templates.env.globals["usd"] = _usd


def _demo_mode() -> bool:
    from fixed_income_lab.demo import is_demo_path

    return is_demo_path(load_settings().database_path)


templates.env.globals["demo_mode"] = _demo_mode

app = FastAPI(title="Fixed Income Lab", docs_url=None, redoc_url=None)


class _NoRawHtml(md.extensions.Extension):
    """Report Markdown contains user-entered text (provider, product, bucket names): render raw HTML as text and
    drop links or images whose URL scheme is not http(s)."""

    class _SafeUrls(md.treeprocessors.Treeprocessor):
        def run(self, root):
            for el in root.iter():
                for attr in ("href", "src"):
                    v = el.get(attr)
                    if v is not None and urlsplit(v.strip()).scheme.lower() not in ("", "http", "https"):
                        el.set(attr, "#")

    def extendMarkdown(self, m):
        m.preprocessors.deregister("html_block")
        m.inlinePatterns.deregister("html")
        m.treeprocessors.register(self._SafeUrls(m), "safe_urls", 0)


def render_markdown(text: str) -> str:
    return md.markdown(text, extensions=["tables", _NoRawHtml()])


LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}


@app.middleware("http")
async def _local_only(request: Request, call_next):
    """Defences for a local, unauthenticated app. While bound to localhost (the default; `web` sets FIL_WEB_BIND),
    refuse other Host headers (DNS rebinding). Always refuse form posts whose Origin is another site (CSRF)."""
    host_header = request.headers.get("host") or ""
    if os.environ.get("FIL_WEB_BIND", "127.0.0.1") in ("127.0.0.1", "localhost", "::1"):
        if host_header.rsplit(":", 1)[0] not in LOCAL_HOSTS:
            return Response("unexpected Host header", status_code=400)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin is not None and urlsplit(origin).netloc != host_header:
        return Response("cross-site request refused", status_code=403)
    return await call_next(request)



_PLOTLY_JS = None
LINE_BREAK_DAYS = 10
CHART_LAYOUT = dict(template="plotly_white", margin=dict(l=50, r=20, t=40, b=40), height=380,
                    legend=dict(orientation="h", y=-0.2), hovermode="x unified")


def _state():
    s = load_settings()
    conn = db.connect(s.database_path)
    db.init_db(conn)
    return s, conn


@app.get("/static/plotly.min.js")
def plotly_js() -> Response:
    global _PLOTLY_JS
    if _PLOTLY_JS is None:
        _PLOTLY_JS = get_plotlyjs()
    return Response(_PLOTLY_JS, media_type="application/javascript",
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/static/style.css")
def style() -> FileResponse:
    return FileResponse(HERE / "static" / "style.css", media_type="text/css")


def _gapped(points: list[tuple[date, Decimal]], scale: Decimal = Decimal(1)) -> tuple[list[str], list]:
    """x/y lists with None inserted where observations are more than LINE_BREAK_DAYS apart, so the chart
    never draws a line across a stretch with no observations."""
    xs: list[str] = []
    ys: list = []
    prev: date | None = None
    for d, v in points:
        if prev and (d - prev).days > LINE_BREAK_DAYS:
            xs.append((prev + timedelta(days=1)).isoformat())
            ys.append(None)
        xs.append(d.isoformat())
        ys.append(float(v * scale))  # chart rendering only
        prev = d
    return xs, ys


def _curve_fig(cur: curves.Curve, prior: curves.Curve, available: set[str], title: str) -> str:
    fig = go.Figure()
    for c, dash in ((prior, "dot"), (cur, "solid")):
        pts = [p for p in c.points if p.spec.series_id in available]
        fig.add_trace(go.Scatter(
            x=[p.spec.maturity_years for p in pts], y=[float(p.value) if p.value is not None else None for p in pts],
            mode="lines+markers", connectgaps=False, name=str(c.curve_date), line=dict(dash=dash),
            text=[p.spec.series_id for p in pts],
            hovertemplate="%{text}: %{y:.2f}%<extra>" + str(c.curve_date) + "</extra>"))
    fig.update_layout(title=title, **CHART_LAYOUT)
    fig.update_layout(hovermode="closest")
    fig.update_xaxes(title="Maturity (years, actual spacing)", rangemode="tozero")
    fig.update_yaxes(title="Yield (%)", ticksuffix="%")
    return fig.to_json()


def _history_fig(series_points: dict, ids: list[tuple[str, str]], title: str, ytitle: str) -> str:
    fig = go.Figure()
    for sid, label in ids:
        xs, ys = _gapped(series_points.get(sid, []))
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", name=label, connectgaps=False))
    fig.update_layout(title=title, **CHART_LAYOUT)
    end = max((pts[-1][0] for sid, _ in ids if (pts := series_points.get(sid))), default=date.today())
    start = end - timedelta(days=5 * 365)
    window = [float(v) for sid, _ in ids for d, v in series_points.get(sid, []) if d >= start]
    if window:  # initial y range fits the default 5-year window; zoom/"all" rescales
        pad = (max(window) - min(window)) * 0.08 or 0.5
        fig.update_yaxes(range=[min(window) - pad, max(window) + pad])
    fig.update_xaxes(range=[start.isoformat(), end.isoformat()],
                     rangeselector=dict(x=1, xanchor="right", y=1.02, buttons=[
                         dict(count=1, label="1y", step="year", stepmode="backward"),
                         dict(count=5, label="5y", step="year", stepmode="backward"),
                         dict(count=10, label="10y", step="year", stepmode="backward"),
                         dict(step="all", label="all")]))
    fig.update_yaxes(title=ytitle)
    return fig.to_json()


def _parse_date(v: str | None) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        return None


@app.get("/", response_class=HTMLResponse)
def overview(request: Request, compare: str | None = None) -> HTMLResponse:
    s, conn = _state()
    ctx = build_context(conn, s, with_funds=False, with_credit=False)
    available = {r["series_id"] for r in db.series_rows(conn) if r["availability"] != "unavailable"}
    cmp_date = _parse_date(compare)
    if cmp_date:
        nominal_prior = curves.curve_on(conn, NOMINAL, cmp_date, ctx.nominal.source)
        real_prior = curves.curve_on(conn, REAL, cmp_date, ctx.real.source)
    else:
        nominal_prior, real_prior = ctx.nominal_prior, ctx.real_prior
    pts = ctx.snapshot.series_points
    charts = {
        "nominal": _curve_fig(ctx.nominal, nominal_prior, available,
                              f"Nominal Treasury par yield curve ({SOURCE_LABELS[ctx.nominal.source]})"),
        "real": _curve_fig(ctx.real, real_prior, available,
                           f"Real Treasury par yield curve, TIPS-based ({SOURCE_LABELS[ctx.real.source]})"),
        # History charts use FRED: the longest history (from 1962). Treasury's official file starts in 1990.
        "history": _history_fig(pts, [("DGS3MO", "3M"), ("DGS2", "2Y"), ("DGS10", "10Y"), ("DGS30", "30Y"),
                                      ("DFII10", "10Y real")], "Treasury benchmark history (%, FRED)", "Yield (%)"),
        "spreads": _history_fig(pts, [("us_treasury_10y_2y_spread:FRED", "10Y−2Y (bps)"),
                                      ("us_treasury_10y_3m_spread:FRED", "10Y−3M (bps)")],
                                "Curve spreads (basis points, FRED)", "bps"),
        "breakevens": _history_fig(pts, [("us_breakeven_proxy_5y:FRED", "5Y breakeven proxy"),
                                         ("us_breakeven_proxy_10y:FRED", "10Y breakeven proxy")],
                                   "Breakeven inflation proxies (nominal − real, %, FRED)", "%"),
    }
    conn.close()
    return templates.TemplateResponse(request, "overview.html", {
        "ctx": ctx, "snap": ctx.snapshot, "charts": charts, "nominal_prior": nominal_prior,
        "real_prior": real_prior, "compare": cmp_date, "available": available, "page": "overview"})


@app.get("/cash", response_class=HTMLResponse)
def cash_desk(request: Request, capital: str | None = None, added: int | None = None,
              error: str | None = None, saved: str | None = None) -> HTMLResponse:
    s, conn = _state()
    cap = None
    if capital:
        try:
            cap = Decimal(capital.replace(",", "").replace("$", ""))
            if cap <= 0:
                raise InvalidOperation
        except InvalidOperation:
            error, cap = f"invalid capital amount {capital!r}", None
    ctx = build_context(conn, s, capital=cap, with_funds=False, with_credit=False)
    history = cash_mod.all_observations(conn)
    balances = cash_mod.all_balances(conn)
    product_meta = cash_mod.products(conn)
    conn.close()
    return templates.TemplateResponse(request, "cash.html", {
        "ctx": ctx, "desk": ctx.desk, "history": history, "balances": balances, "product_meta": product_meta,
        "added": added, "error": error, "saved": saved, "page": "cash",
        "today": date.today().isoformat(), "settings": s})


@app.post("/cash")
def cash_add(
    request: Request,
    provider: str = Form(...), product_name: str = Form(...), category: str = Form(...),
    published_yield: str = Form(...), yield_convention: str = Form(...), observation_date: str = Form(...),
    source_reference: str = Form(...), verification_status: str = Form("published_source"), role: str = Form(""),
    state_tax_treatment: str = Form(""), local_tax_treatment: str = Form(""),
    state_taxable_fraction: str = Form(""), local_taxable_fraction: str = Form(""),
    tax_treatment_basis: str = Form(""), deposit_insurance: str = Form(""), liquidity: str = Form(""),
    expense_treatment: str = Form("unknown"), minimum_balance_usd: str = Form(""), notes: str = Form(""),
):
    s, conn = _state()
    blank = lambda v: v.strip() or None  # noqa: E731
    try:
        obs = cash_mod.CashObservationIn(
            provider=provider, product_name=product_name, category=category, published_yield=published_yield,
            yield_convention=yield_convention, observation_date=observation_date, source_reference=source_reference,
            verification_status=verification_status,
            state_tax_treatment=blank(state_tax_treatment), local_tax_treatment=blank(local_tax_treatment),
            state_taxable_fraction=blank(state_taxable_fraction), local_taxable_fraction=blank(local_taxable_fraction),
            tax_treatment_basis=blank(tax_treatment_basis), deposit_insurance=blank(deposit_insurance),
            liquidity=blank(liquidity), expense_treatment=expense_treatment.strip() or "unknown",
            minimum_balance_usd=blank(minimum_balance_usd), notes=notes)
    except ValidationError as exc:
        msg = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in exc.errors())
        conn.close()
        return RedirectResponse(f"/cash?error={quote(msg)}", status_code=303)
    oid = cash_mod.add_observation(conn, obs)
    cash_mod.set_product(conn, obs.provider, obs.product_name, role=role.strip() or None)
    conn.close()
    return RedirectResponse(f"/cash?added={oid}", status_code=303)


@app.post("/cash/balance")
def cash_balance(provider_product: str = Form(...), balance_usd: str = Form(...), as_of_date: str = Form(...),
                 source_reference: str = Form("manual entry")):
    _, conn = _state()
    provider, _, product = provider_product.partition("||")
    try:
        bal = cash_mod.BalanceIn(provider=provider, product_name=product, balance_usd=balance_usd.replace(",", ""),
                                 as_of_date=as_of_date, source_reference=source_reference or "manual entry")
    except ValidationError as exc:
        conn.close()
        msg = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in exc.errors())
        return RedirectResponse(f"/cash?error={quote(msg)}", status_code=303)
    cash_mod.add_balance(conn, bal)
    conn.close()
    return RedirectResponse("/cash?saved=balance", status_code=303)


@app.post("/cash/product")
def cash_product(provider_product: str = Form(...), role: str = Form(""), liquidity_requirement: str = Form(""),
                 notes: str = Form("")):
    _, conn = _state()
    provider, _, product = provider_product.partition("||")
    try:
        cash_mod.set_product(conn, provider, product, role or None, liquidity_requirement, notes or None)
    except ValueError as exc:
        conn.close()
        return RedirectResponse(f"/cash?error={quote(str(exc))}", status_code=303)
    conn.close()
    return RedirectResponse("/cash?saved=product", status_code=303)


@app.get("/research", response_class=HTMLResponse)
def research(request: Request, report_date: str | None = None) -> HTMLResponse:
    s = load_settings()
    reports = list_reports(s)
    chosen = report_date if report_date in reports else (reports[0] if reports else None)
    html, data = None, None
    if chosen:
        base = s.reports_dir / "daily"
        html = render_markdown((base / f"{chosen}.md").read_text())
        data = json.loads((base / f"{chosen}.json").read_text())
    return templates.TemplateResponse(request, "research.html", {
        "reports": reports, "chosen": chosen, "report_html": html, "report": data, "page": "research",
        "settings": s})


@app.get("/reports/{name}")
def report_file(name: str) -> FileResponse:
    s = load_settings()
    stem, _, ext = name.rpartition(".")
    if ext not in ("md", "json") or stem not in list_reports(s):
        raise HTTPException(404)
    return FileResponse(s.reports_dir / "daily" / name)


@app.get("/exports/{name}")
def export_file(name: str) -> FileResponse:
    if name not in ("market_benchmarks.v1.json", "capital_alternatives.v1.json", "fund_research.v1.json",
                    "credit_research.v1.json"):
        raise HTTPException(404)
    s = load_settings()
    path = s.exports_dir / name
    if not path.exists():
        raise HTTPException(404, "export not generated yet; run `fixed-income-lab export`")
    return FileResponse(path, media_type="application/json")


# ---------------------------------------------------------------------------------------------- valuation

VALUATION_DEFAULTS = {"face": "1000", "coupon": "4.50", "maturity": "10", "frequency": "2", "mode": "yield"}


def _price_yield_fig(val: bonds.Valuation, scen: list[bonds.Scenario]) -> str:
    base = val.ytm
    ys, ps = [], []
    for i in range(-30, 31):
        y = base + Decimal(i) * Decimal("0.1")
        try:
            ps.append(float(bonds.clean_price(val.bond, y)))
            ys.append(float(y))
        except ValueError:
            continue
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=ys, y=ps, mode="lines", name="Clean price (full repricing)"))
    pts = [s for s in scen if s.clean_price is not None]
    fig.add_trace(go.Scatter(x=[float(s.ytm) for s in pts], y=[float(s.clean_price) for s in pts],
                             mode="markers+text", text=[f"{s.shift_bps:+d}" for s in pts], textposition="top center",
                             name="Scenarios (bps)"))
    d_line = [float(bonds.duration_only_clean_price(val, Decimal(str(y)))) for y in ys]
    fig.add_trace(go.Scatter(x=ys, y=d_line, mode="lines", line=dict(dash="dot"), name="Duration-only approximation"))
    fig.update_layout(title="Price / yield relationship (hypothetical bond)", **CHART_LAYOUT)
    fig.update_layout(hovermode="closest")
    fig.update_xaxes(title="Yield to maturity (%)")
    fig.update_yaxes(title="Clean price (USD)")
    return fig.to_json()


@app.get("/valuation", response_class=HTMLResponse)
def valuation(request: Request, face: str | None = None, coupon: str | None = None, maturity: str | None = None,
              frequency: str | None = None, mode: str | None = None, market_yield: str | None = None,
              price: str | None = None, ref: str | None = None) -> HTMLResponse:
    s, conn = _state()
    ctx = build_context(conn, s, with_funds=False, with_credit=False)
    conn.close()
    refs = [(bid, b) for bid in benchmark_ids(NOMINAL)
            if (b := ctx.snapshot.benchmarks.get(bid)) and b.value is not None]
    ref_state = ctx.snapshot.benchmarks.get(ref) if ref else None
    form = {"face": face or VALUATION_DEFAULTS["face"], "coupon": coupon or VALUATION_DEFAULTS["coupon"],
            "maturity": maturity or VALUATION_DEFAULTS["maturity"], "frequency": frequency or "2",
            "mode": mode or "yield", "market_yield": market_yield, "price": price or ""}
    if ref_state is not None:
        form["market_yield"] = format(ref_state.value, "f")
        form["mode"] = "yield"
        form["maturity"] = maturity or format(Decimal(ref_state.spec.maturity_months) / 12, "f")
    if not form["market_yield"]:
        ten = ctx.snapshot.benchmarks.get("us_treasury_10y")
        form["market_yield"] = format(ten.value, "f") if ten and ten.value is not None else "4.50"
    error = val = scen = chart = None
    try:
        bond = bonds.Bond(face=form["face"], coupon_rate=form["coupon"], maturity_years=form["maturity"],
                          frequency=int(form["frequency"]))
        if form["mode"] == "price":
            if not form["price"]:
                raise ValueError("enter a clean price (USD for the given face) or switch to yield mode")
            val = bonds.value(bond, clean_price=Decimal(form["price"].replace(",", "")))
        else:
            val = bonds.value(bond, ytm=Decimal(form["market_yield"]))
        scen = bonds.scenarios(val)
        chart = _price_yield_fig(val, scen)
    except (ValueError, TypeError, InvalidOperation, ArithmeticError) as exc:
        error = str(exc) or type(exc).__name__
    return templates.TemplateResponse(request, "valuation.html", {
        "form": form, "val": val, "scen": scen, "chart": chart, "error": error, "refs": refs,
        "ref_state": ref_state, "page": "valuation", "as_of": ctx.nominal.curve_date})


# ---------------------------------------------------------------------------------------------- ladders

STRATEGY_COLORS = ["#6b7280", "#2563eb", "#059669", "#d97706", "#7c3aed"]


def _dec(v: str | None, default: Decimal | None = None) -> Decimal | None:
    if v is None or not str(v).strip():
        return default
    return Decimal(str(v).replace(",", "").replace("$", "").strip())


def _parse_requirements(text: str, start: date) -> list[lad.Requirement]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3:
            raise ValueError(f"requirement line {n}: use 'name | amount | YYYY-MM-DD' (or '+N' months)")
        name, amount, when = parts
        d = lad.add_months(start, int(when[1:])) if when.startswith("+") else date.fromisoformat(when)
        examples = {(r.name, r.amount, r.date) for r in lad.example_requirements(start)}
        amt = _dec(amount)
        out.append(lad.Requirement(name, amt, d, "research_example" if (name, amt, d) in examples else "user_entered"))
    return out


def _examples_text(start: date) -> str:
    return "\n".join(f"{r.name} | {r.amount} | {r.date.isoformat()}" for r in lad.example_requirements(start))


def _availability_fig(comp: lad.Comparison) -> str:
    fig = go.Figure()
    for i, r in enumerate(comp.results.values()):
        if not r.ok:
            continue
        ds = sorted(r.snapshots)
        fig.add_trace(go.Scatter(x=[d.isoformat() for d in ds],
                                 y=[float(r.snapshots[d].accessible_if_rolling_stopped) for d in ds],
                                 mode="lines", line=dict(shape="hv", color=STRATEGY_COLORS[i % 5]), name=r.spec.label))
    for q in comp.requirements:
        if comp.inputs.start <= q.date <= comp.inputs.horizon_end:
            fig.add_trace(go.Scatter(x=[q.date.isoformat()], y=[float(q.amount)], mode="markers",
                                     marker=dict(symbol="x", size=10, color="#dc2626"), name=q.name, showlegend=False,
                                     hovertemplate=f"{q.name}: ${q.amount:,}<extra></extra>"))
    fig.update_layout(title="Capital accessible without early sales (modeled)", **CHART_LAYOUT)
    fig.update_yaxes(title="USD", rangemode="tozero")
    return fig.to_json()


def _timeline_fig(r: lad.StrategyResult) -> str:
    ds = sorted(r.snapshots)
    x = [d.isoformat() for d in ds]
    fig = go.Figure()
    for name, attr, color in (("Accessible cash", "accessible", "#059669"),
                              ("Matured & rolled (could be kept if rolling stops)", "rollable", "#93c5fd"),
                              ("Locked until maturity", "locked", "#1e3a8a")):
        fig.add_trace(go.Bar(x=x, y=[float(getattr(r.snapshots[d], attr)) for d in ds], name=name,
                             marker_color=color))
    fig.update_layout(title=f"Maturity timeline: {r.spec.label}", barmode="stack", **CHART_LAYOUT)
    fig.update_yaxes(title="USD")
    return fig.to_json()


@app.get("/ladders", response_class=HTMLResponse)
def ladders_page(request: Request) -> HTMLResponse:  # noqa: C901 - form parsing
    q = request.query_params
    s, conn = _state()
    start = fr.today_in(s.timezone)
    snap = build_snapshot(conn, start, s.market_stale_after_business_days)  # the page needs only the snapshot
    cm = s.capital_maturity
    stored = bk.list_buckets(conn)
    default_cash = lad.default_cash_rate(conn, cm.fallback_cash_apy)
    products = [r for r in cash_mod.latest_by_product(conn) if r["yield_convention"] == cv.BANK_APY]
    conn.close()
    error, comp, view = None, None, None
    form = {
        "capital": q.get("capital") or str(s.default_capital_usd),
        "cash": q.get("cash") or str(cm.cash_allocation_usd),
        "apy": q.get("apy") or (str(default_cash.apy) if default_cash else ""),
        "horizon": q.get("horizon") or str(cm.horizon_months),
        "rolling": q.get("rolling", "yes" if cm.rolling else "no"),
        "mode": q.get("mode") or cm.reinvestment,
        "terms": q.getlist("terms") or list(cm.ladder_terms),
        "single": q.get("single") or cm.single_term,
        "custom": {k: q.get(f"c_{k}", str(dict(cm.custom_allocation_usd).get(k, "")) if "capital" not in q else "")
                   for k in lad.TERMS},
        "yields": {k: q.get(f"y_{k}", "") for k in lad.TERMS},
        "min_liquidity": q.get("min_liquidity") or str(bk.total_min_liquidity(stored)),
        "effective": q.get("effective") or "",
        "cash_follows": q.get("cash_follows", "yes" if cm.cash_follows_scenario else "no"),
        "checkpoints": q.get("checkpoints", ""),
        "include_buckets": q.get("include_buckets", "yes"),
        "reqs": _examples_text(start) if q.get("examples") else q.get("reqs", ""),
        "tax": {k: q.get(k, "") for k in ("fed", "state", "local", "niit")},
        "view": q.get("view") or "cash_and_ladder",
    }
    profile = s.tax_profile
    try:
        tax_over = {k: _dec(v) for k, v in form["tax"].items() if v.strip()}
        if tax_over:
            p = s.tax_profile
            profile = TaxProfile("what_if_override", f"What-if override of: {p.label}",
                                 tax_over.get("fed", p.federal_ordinary_rate), tax_over.get("state", p.state_rate),
                                 tax_over.get("local", p.local_rate), tax_over.get("niit", p.niit_rate), p.niit_applies)
        apy = _dec(form["apy"])
        if apy is None:
            raise ValueError("enter a bank APY (no APY-quoted cash product is recorded)")
        if default_cash and apy == default_cash.apy:
            cash_rate = default_cash
        else:
            match = next((r for r in products if Decimal(r["published_yield"]) == apy), None)
            cash_rate = (lad.CashRate(apy, f"{match['provider']} {match['product_name']}", match["verification_status"],
                                      date.fromisoformat(match["observation_date"]), match["source_reference"])
                         if match else lad.CashRate(apy, "user-entered APY", "assumption"))
        reqs = (bk.requirements_from(stored) if form["include_buckets"] == "yes" else []) + \
            _parse_requirements(form["reqs"], start)
        yields = lad.term_yields(snap)
        overrides = {k: _dec(v) for k, v in form["yields"].items() if v.strip()}
        if overrides:
            yields = lad.override_yields(yields, overrides)
        cfg = lad.BuilderConfig(
            capital=_dec(form["capital"]), cash_usd=_dec(form["cash"], Decimal(0)),
            ladder_terms=tuple(form["terms"]), single_term=form["single"],
            custom=tuple((k, _dec(v)) for k, v in form["custom"].items() if v.strip()),
            rolling=form["rolling"] == "yes", min_liquidity=_dec(form["min_liquidity"], Decimal(0)),
            horizon_months=int(form["horizon"]), reinvestment=form["mode"],
            effective_date=date.fromisoformat(form["effective"]) if form["effective"] else None,
            cash_follows_shift=form["cash_follows"] == "yes",
            checkpoint_months=cm.checkpoint_months,
            checkpoint_dates=tuple(date.fromisoformat(x.strip()) for x in form["checkpoints"].split(",") if x.strip()))
        comp = lad.compare(cfg, yields, cash_rate, profile, start, reqs, tax_mode_strategy=form["view"])
        view = comp.results.get(form["view"]) or comp.results[comp.specs[-1].strategy_id]
        if not view.ok:
            view = next((r for r in comp.results.values() if r.ok), view)
    except (ValueError, InvalidOperation, ArithmeticError) as exc:
        error = str(exc) or type(exc).__name__
    charts = {}
    if comp:
        charts["availability"] = _availability_fig(comp)
        if view and view.ok:
            charts["timeline"] = _timeline_fig(view)
    return templates.TemplateResponse(request, "ladders.html", {
        "page": "ladders", "form": form, "comp": comp, "view": view, "error": error, "charts": charts,
        "buckets": stored, "templates_list": bk.TEMPLATES, "terms": lad.TERMS, "modes": lad.REINVESTMENT_MODES,
        "products": products, "start": start, "limitations": lad.LIMITATIONS, "note": lad.HYPOTHETICAL_NOTE,
        "saved": q.get("saved"), "bucket_error": q.get("bucket_error")})


@app.post("/ladders/buckets")
def ladders_bucket_save(name: str = Form(""), template: str = Form(""), purpose: str = Form(""),
                        amount_usd: str = Form("0"), amount_basis: str = Form("hypothetical"),
                        earliest_withdrawal_date: str = Form(""), required_date: str = Form(""),
                        min_immediate_liquidity_usd: str = Form("0"), early_liquidation_acceptable: str = Form("no"),
                        notes: str = Form("")):
    if template in bk.TEMPLATES:
        name = name.strip() or bk.TEMPLATES[template][0]
        purpose = purpose.strip() or bk.TEMPLATES[template][1]
    try:
        b = bk.BucketIn(name=name, purpose=purpose, amount_usd=amount_usd, amount_basis=amount_basis,
                        earliest_withdrawal_date=earliest_withdrawal_date, required_date=required_date,
                        min_immediate_liquidity_usd=min_immediate_liquidity_usd,
                        early_liquidation_acceptable=early_liquidation_acceptable == "yes", notes=notes)
    except (ValidationError, InvalidOperation) as exc:
        msg = "; ".join(e["msg"] for e in exc.errors()) if isinstance(exc, ValidationError) else str(exc)
        return RedirectResponse(f"/ladders?bucket_error={quote(msg)}#buckets", status_code=303)
    _, conn = _state()
    bk.save_bucket(conn, b)
    conn.close()
    return RedirectResponse(f"/ladders?saved={quote(b.name)}#buckets", status_code=303)


@app.post("/ladders/buckets/{bucket_id}/delete")
def ladders_bucket_delete(bucket_id: int):
    _, conn = _state()
    bk.delete_bucket(conn, bucket_id)
    conn.close()
    return RedirectResponse("/ladders#buckets", status_code=303)


# ------------------------------------------------------------------------------------------------- v0.4 funds

def _pct(v: Decimal | None, places: int = 2, signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v:+.{places}f}%" if signed else f"{v:.{places}f}%"


templates.env.globals.update(pct=_pct, FUND_CATEGORIES=fd.CATEGORIES, FUND_FIELDS=fd.FIELDS,
                             FUND_VERIFICATION=fd.VERIFICATION)


def _fund_desk(with_modeled: bool = False):
    s, conn = _state()
    today = fr.today_in(s.timezone)
    cash = None
    if with_modeled:
        snap = build_snapshot(conn, today, s.market_stale_after_business_days)
        cash = cash_mod.build_cash_desk(conn, snap, s.tax_profile, s.default_capital_usd, s.cash_benchmark_series,
                                        s.primary_benchmark_series, s.cash_stale_after_days)
    desk = frs.build_desk(conn, s, today, cash=cash, with_modeled=with_modeled)
    return s, conn, desk


def _growth_fig(aligned: fp.Aligned, labels: dict[str, str], title: str) -> str:
    fig = go.Figure()
    x = [d.isoformat() for d in aligned.dates]
    for key, vals in aligned.growth.items():
        dash = "dot" if key.startswith("model_") else None
        fig.add_trace(go.Scatter(x=x, y=[float(v) for v in vals], name=labels.get(key, key), mode="lines",
                                 line=dict(dash=dash)))
    fig.update_layout(title=title, yaxis_title="Growth of 10,000", **CHART_LAYOUT)
    return fig.to_json()


def _drawdown_fig(series: fp.Series) -> str:
    curve = fp.drawdown_curve(series.points)
    fig = go.Figure(go.Scatter(x=[d.isoformat() for d, _ in curve], y=[float(v) for _, v in curve], fill="tozeroy",
                               mode="lines", name="Drawdown", line=dict(color="#b23b3b")))
    fig.update_layout(title=f"Drawdown from running peak ({series.kind_label}, {series.frequency})",
                      yaxis_title="%", **CHART_LAYOUT)
    return fig.to_json()


def _scenario_fig(views: list[frs.FundView]) -> str:
    fig = go.Figure()
    for v in views:
        if v.scenarios:
            fig.add_trace(go.Scatter(x=[sc.shift_bps for sc in v.scenarios],
                                     y=[float(sc.price_change_pct) for sc in v.scenarios], name=v.ticker,
                                     mode="lines+markers"))
    fig.update_layout(title="Estimated price change for parallel yield shifts (−duration × Δy)",
                      xaxis_title="Yield change (bps)", yaxis_title="Price change (%)",
                      **(CHART_LAYOUT | {"hovermode": "closest"}))
    fig.update_xaxes(type="linear")
    return fig.to_json()


@app.get("/funds", response_class=HTMLResponse)
def funds_page(request: Request, category: str = "", q: str = "", incomplete: str = "") -> HTMLResponse:
    s, conn, desk = _fund_desk()
    views = [v for v in desk.views.values()
             if (not category or v.fund.category == category)
             and (not q or q.lower() in (v.ticker + " " + v.name + " " + v.fund.issuer).lower())
             and (incomplete != "1" or v.quality.missing)]
    observations = frs.research_observations(conn, desk, s)
    conn.close()
    return templates.TemplateResponse(request, "funds.html", {
        "page": "funds", "desk": desk, "views": views, "category": category, "q": q, "incomplete": incomplete,
        "observations": observations, "limitations": frs.LIMITATIONS, "universe_path": s.funds.universe_path})


@app.get("/funds/compare", response_class=HTMLResponse)
def funds_compare_page(request: Request) -> HTMLResponse:
    qp = request.query_params
    s, conn, desk = _fund_desk(with_modeled=True)
    conn.close()
    keys = qp.getlist("k") or ["SGOV", "IEF", "LQD", "HYG", "model_tbill_3m", "model_cmt_10y"]
    keys = [k for k in keys if k in desk.views or k in desk.modeled]
    start, end = _parse_date(qp.get("start")), _parse_date(qp.get("end"))
    try:
        capital = Decimal(qp.get("capital") or s.default_capital_usd)
    except InvalidOperation:
        capital = s.default_capital_usd
    comp = frs.compare(desk, keys, start, end) if keys else None
    labels = {k: (desk.views[k].ticker if k in desk.views else desk.modeled[k].label) for k in keys}
    growth = _growth_fig(comp.aligned, labels, "Growth of 10,000 over the common period") \
        if comp and comp.aligned else None
    selected = [desk.views[k] for k in keys if k in desk.views]
    return templates.TemplateResponse(request, "funds_compare.html", {
        "page": "funds", "desk": desk, "keys": keys, "comp": comp, "growth": growth, "selected": selected,
        "labels": labels, "start": qp.get("start", ""), "end": qp.get("end", ""), "capital": capital,
        "scenario_fig": _scenario_fig(selected) if any(v.scenarios for v in selected) else None,
        "shifts": s.funds.scenario_shifts_bps, "alternatives": desk.alternatives(),
        "parallel_note": frs.PARALLEL})


@app.get("/funds/{ticker}", response_class=HTMLResponse)
def fund_detail(request: Request, ticker: str, saved: str | None = None, error: str | None = None) -> HTMLResponse:
    s, conn, desk = _fund_desk()
    v = desk.views.get(ticker.upper())
    if v is None:
        conn.close()
        raise HTTPException(404, f"{ticker} is not in the enabled research universe")
    dists = fd.distributions(conn, v.ticker)[-13:][::-1]
    history = {k: fd.observation_history(conn, v.ticker, k) for k in ("sec_yield_30d_pct", "sec_yield_7d_pct",
                                                                       "effective_duration_years",
                                                                       "option_adjusted_duration_years")}
    conn.close()
    growth = None
    if v.series is not None:
        a = fp.align([v.series])
        growth = _growth_fig(a, {v.ticker: v.series.label}, f"{v.ticker}: {v.series.kind_label}") if a else None
    return templates.TemplateResponse(request, "fund_detail.html", {
        "page": "funds", "v": v, "dists": dists, "history": {k: h for k, h in history.items() if h},
        "growth": growth, "drawdown_fig": _drawdown_fig(v.series) if v.series else None,
        "scenario_fig": _scenario_fig([v]) if v.scenarios else None, "parallel_note": frs.PARALLEL,
        "saved": saved, "error": error, "today": fr.today_in(s.timezone).isoformat(),
        "fields": [f for f in fd.FIELDS.values() if not f.key.startswith("official_return_")]})


@app.post("/funds/{ticker}/observe")
def fund_observe(ticker: str, field: str = Form(...), value: str = Form(...), as_of_date: str = Form(...),
                 source_reference: str = Form(...), verification_status: str = Form("user_reported_unconfirmed"),
                 notes: str = Form("")):
    s, conn = _state()
    universe = fd.load_universe(s.root, s.funds.universe_path)
    if ticker.upper() not in universe.funds:
        conn.close()
        raise HTTPException(404)
    try:
        o = fd.ObservationIn(ticker=ticker, field=field, value=value, as_of_date=as_of_date, source="MANUAL",
                             source_reference=source_reference, verification_status=verification_status, notes=notes)
        fd.record_observation(conn, o, db.utcnow())
        conn.commit()
    except (ValidationError, ValueError) as exc:
        conn.close()
        msg = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
        return RedirectResponse(f"/funds/{ticker.upper()}?error={quote(msg)}#observe", status_code=303)
    conn.close()
    return RedirectResponse(f"/funds/{ticker.upper()}?saved={quote(field)}#observe", status_code=303)


# ------------------------------------------------------------------------------------------------ v0.5 credit

from fixed_income_lab.research import credit as cr  # noqa: E402
from fixed_income_lab.research import credit_compare as ccmp  # noqa: E402
from fixed_income_lab.research import credit_premium as cprem  # noqa: E402
from fixed_income_lab.research import credit_scenarios as cscn  # noqa: E402

ICE_CHART = (("BAMLC0A0CM", "IG"), ("BAMLC0A1CAAA", "AAA"), ("BAMLC0A3CA", "A"), ("BAMLC0A4CBBB", "BBB"),
             ("BAMLH0A0HYM2", "HY"), ("BAMLH0A1HYBB", "BB"), ("BAMLH0A2HYB", "B"), ("BAMLH0A3HYC", "CCC & lower"))
LONG_CHART = (("BAA10Y", "Moody's Baa − 10Y Treasury"), ("AAA10Y", "Moody's Aaa − 10Y Treasury"),
              ("baa_minus_aaa_yield", "Moody's Baa − Aaa"))


def _lines_fig(lines: list[tuple[str, list, str]], title: str, ytitle: str, y2title: str | None = None,
               start: date | None = None, end: date | None = None) -> str:
    fig = go.Figure()
    for label, pts, axis in lines:
        sel = [(d, v) for d, v in pts if (start is None or d >= start) and (end is None or d <= end)]
        if not sel:
            continue
        fig.add_trace(go.Scatter(x=[d.isoformat() for d, _ in sel], y=[float(v) for _, v in sel], name=label,
                                 mode="lines", yaxis="y2" if axis == "y2" else "y",
                                 line=dict(dash="dot") if axis == "y2" else None))
    layout = dict(CHART_LAYOUT, title=title, yaxis=dict(title=ytitle))
    if y2title:
        layout["yaxis2"] = dict(title=y2title, overlaying="y", side="right", showgrid=False)
    fig.update_layout(**layout)
    return fig.to_json()


def _credit_state():
    s, conn = _state()
    today = fr.today_in(s.timezone)
    desk = cr.build_credit_desk(conn, s, today)
    return s, conn, desk, today


@app.get("/credit", response_class=HTMLResponse)
def credit_page(request: Request) -> HTMLResponse:
    s, conn, desk, today = _credit_state()
    fdesk = frs.build_desk(conn, s, today, with_modeled=False)
    conn.close()
    obs = cr.research_observations(desk, s, fdesk.views)
    ice = _lines_fig([(lab, desk.series[k].points, "y") for k, lab in ICE_CHART],
                     "ICE BofA option-adjusted spreads (bps) — available window only", "bps")
    tsy10 = desk.treasury.get("TSY_10Y", [])
    long = _lines_fig([(lab, desk.state(k).points, "y") for k, lab in LONG_CHART]
                      + [("10Y Treasury par yield (%)", tsy10, "y2")],
                      "Moody's yield spreads (bps, nominal, not option-adjusted) with the 10Y Treasury yield", "bps",
                      "Treasury yield (%)")
    pct = _lines_fig([("Moody's Baa − 10Y: percentile within history to date",
                       cr.expanding_percentiles(desk.series["BAA10Y"].points), "y"),
                      ("ICE HY OAS: percentile within history to date",
                       cr.expanding_percentiles(desk.series["BAMLH0A0HYM2"].points, 126), "y")],
                     "As-of percentiles (each point uses only data available on that date)", "percentile")
    groups = [("Option-adjusted spreads", desk.by_metric(cs.OAS)),
              ("Effective yields", desk.by_metric(cs.EFFECTIVE_YIELD)),
              ("Moody's yields and yield spreads", desk.by_metric(cs.YIELD) + desk.by_metric(cs.YIELD_SPREAD)),
              ("Differentials (same-date)", list(desk.differentials.values())),
              ("Total-return indexes", desk.by_metric(cs.TOTAL_RETURN_INDEX))]
    return templates.TemplateResponse(request, "credit.html", {
        "page": "credit", "desk": desk, "groups": groups, "ice_fig": ice, "long_fig": long, "pct_fig": pct,
        "observations": obs, "limitations": cr.LIMITATIONS, "pairs": ccmp.pairs(fdesk), "lags": cr.LAGS})


@app.get("/credit/cycles", response_class=HTMLResponse)
def credit_cycles_page(request: Request, period: str = "gfc", start: str | None = None,
                       end: str | None = None) -> HTMLResponse:
    s, conn, desk, today = _credit_state()
    fdesk = frs.build_desk(conn, s, today, with_modeled=False)
    conn.close()
    periods = cr.parse_periods(list(s.credit.periods))
    custom_start, custom_end = _parse_date(start), _parse_date(end)
    if custom_start:
        p = cr.Period("custom", "Custom window", custom_start, custom_end)
    else:
        p = next((x for x in periods if x.key == period), periods[0] if periods else None)
    res = cr.cycle(desk, p, fdesk.views) if p else None
    pad = timedelta(days=90)
    fig = None
    if p:
        lines = [(lab, desk.state(k).points, "y") for k, lab in
                 (("BAMLC0A0CM", "ICE IG OAS"), ("BAMLH0A0HYM2", "ICE HY OAS"), ("BAMLC0A4CBBB", "ICE BBB OAS"),
                  ("BAA10Y", "Moody's Baa − 10Y"), ("baa_minus_aaa_yield", "Moody's Baa − Aaa"))]
        lines += [("10Y Treasury (%)", desk.treasury.get("TSY_10Y", []), "y2"),
                  ("2Y Treasury (%)", desk.treasury.get("TSY_2Y", []), "y2")]
        fig = _lines_fig(lines, f"{p.name}: spreads (bps) and Treasury yields (%)", "bps", "Treasury yield (%)",
                         p.start - pad, (p.end or today) + pad)
    return templates.TemplateResponse(request, "credit_cycles.html", {
        "page": "credit", "periods": periods, "period": p, "res": res, "fig": fig,
        "start": start or "", "end": end or ""})


@app.get("/credit/tools", response_class=HTMLResponse)
def credit_tools_page(request: Request) -> HTMLResponse:
    qp = request.query_params
    s, conn, desk, today = _credit_state()
    fdesk = frs.build_desk(conn, s, today, with_modeled=False)
    conn.close()
    hy = desk.series["BAMLH0A0HYM2"]
    default_spread = str(hy.latest[1]) if hy.points else "400"
    form = {"spread": qp.get("spread") or default_spread,
            "pd": qp.get("pd") or str(s.credit.premium_default_probability_pct),
            "recovery": qp.get("recovery") or str(s.credit.premium_recovery_pct),
            "amount": qp.get("amount") or "10000"}
    error, prem, grid = None, None, None
    try:
        src = (f"observed ICE BofA US HY OAS on {hy.latest[0]}" if hy.points and form["spread"] == default_spread
               else "user assumption")
        inp = cprem.PremiumInputs(Decimal(form["spread"]), Decimal(form["pd"]), Decimal(form["recovery"]),
                                  Decimal(form["amount"]), src)
        prem = cprem.premium(inp)
        grid = cprem.sensitivity(inp, cprem.DEFAULT_PDS, cprem.DEFAULT_RECOVERIES)
    except InvalidOperation:
        error = "invalid number in the premium inputs"
    except ValueError as exc:
        error = str(exc)
    presets = cscn.parse_scenarios(list(s.credit.scenarios))
    key = qp.get("scenario") or (presets[1].key if len(presets) > 1 else "custom")
    preset = next((x for x in presets if x.key == key), None)
    try:
        sc = cscn.Scenario("custom", "Custom", Decimal(qp["gov"]), Decimal(qp["ig"]), Decimal(qp["hy"])) \
            if key == "custom" and "gov" in qp else preset or cscn.Scenario("custom", "Custom", Decimal(0),
                                                                            Decimal(0), Decimal(0))
    except (InvalidOperation, KeyError):
        sc, error = cscn.Scenario("custom", "Custom", Decimal(0), Decimal(0), Decimal(0)), "invalid scenario input"
    effects = cscn.fund_effects(fdesk.views, sc, s.credit.scenario_funds)
    all_presets = [(p, cscn.fund_effects(fdesk.views, p, s.credit.scenario_funds)) for p in presets]
    return templates.TemplateResponse(request, "credit_tools.html", {
        "page": "credit", "form": form, "prem": prem, "grid": grid, "recoveries": cprem.DEFAULT_RECOVERIES,
        "error": error, "not_profit": cprem.NOT_PROFIT, "presets": presets, "sc": sc, "key": key,
        "effects": effects, "all_presets": all_presets, "limits": cscn.LIMITS})
