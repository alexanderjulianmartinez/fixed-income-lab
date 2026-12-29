"""v0.4 fixed-income fund research desk.

Fund data are SYNTHETIC snapshots (tests/fixtures/synthetic_fund_snapshots.json, invented values) stored through
the generic `funds.store_snapshot` interface. Arithmetic tests use small hand-built series whose expected values
are derived independently (Fraction or closed forms).
Everything is stored in temporary databases.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import fund_ingest
from fixed_income_lab.research import fund_models as fm
from fixed_income_lab.research import fund_performance as fp
from fixed_income_lab.research import fund_research as frs
from fixed_income_lab.research import fund_tax as ftx
from fixed_income_lab.research import funds as fd

D = Decimal
FIX = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[1]
RETRIEVED = date(2026, 12, 18)
AT = datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
TOL = D("1e-20")


def dec(f: Fraction) -> Decimal:
    return D(f.numerator) / D(f.denominator)


def _d(v: str | None) -> date | None:
    return None if v is None else date.fromisoformat(v)


def _snapshot(d: dict) -> fd.FundSnapshot:
    dist_dates = ("ex_date", "record_date", "pay_date")
    return fd.FundSnapshot(
        d["ticker"], d["source"], d["source_reference"],
        observations=[fd.ObservationIn(**o) for o in d["observations"]],
        breakdowns=[(k, date.fromisoformat(a), lab, D(w)) for k, a, lab, w in d["breakdowns"]],
        distributions=[fd.DistributionRow(**{k: (_d(v) if k in dist_dates else (None if v is None else D(v)))
                                              for k, v in r.items()}) for r in d["distributions"]],
        return_index=[(date.fromisoformat(a), D(v)) for a, v in d["return_index"]],
        return_index_basis=d["return_index_basis"],
        prices=[(date.fromisoformat(a), D(v)) for a, v in d["prices"]], price_type=d["price_type"])


SNAPSHOTS = [_snapshot(d) for d in json.loads((FIX / "synthetic_fund_snapshots.json").read_text())["snapshots"]]


def snap(t: str) -> fd.FundSnapshot:
    return next(s for s in SNAPSHOTS if s.ticker == t and s.observations)


def obs(s: fd.FundSnapshot) -> dict[str, fd.ObservationIn]:
    return {o.field: o for o in s.observations}


def store_fixtures(conn) -> None:
    for s in SNAPSHOTS:
        fd.store_snapshot(conn, s, AT)
    conn.commit()


# --------------------------------------------------------------------------------------------- configuration

def test_universe_config_and_validation():
    u = fd.load_universe(REPO, "config/funds.toml")
    tickers = [f.ticker for f in u.funds.values()]
    for t in ("SGOV", "BIL", "USFR", "TFLO", "SHY", "VGSH", "IEF", "VGIT", "TLT", "VGLT", "TIP", "VTIP", "BND", "AGG",
              "LQD", "VCSH", "HYG", "JNK", "VTEB", "NYF", "VMFXX", "VUSXX", "SPAXX", "SWVXX"):
        assert t in tickers
    assert u.funds["BIL"].tax.us_gov_obligations_pct == D("97.26") and u.funds["BIL"].tax.source
    assert u.funds["VMFXX"].is_money_market and not u.funds["IVV"].is_fixed_income
    base = {"ticker": "ZZZ", "name": "x", "issuer": "x", "instrument_type": "etf", "category": "short_treasury",
            "tax_character": "treasury_fund", "adapter": "manual"}
    with pytest.raises(ValueError, match="category"):
        fd.parse_universe({"fund": [base | {"category": "crypto"}]})
    with pytest.raises(ValueError):  # a tax share needs its source and verification
        fd.parse_universe({"fund": [base | {"tax": {"us_gov_obligations_pct": "90"}}]})


def test_observation_validation():
    ok = fd.ObservationIn(ticker="vmfxx", field="sec_yield_7d_pct", value="4.01%", as_of_date="2026-12-16",
                          source="MANUAL", source_reference="issuer page",
                          verification_status="user_reported_unconfirmed")
    assert ok.ticker == "VMFXX" and ok.value == "4.01" and ok.convention == cv.SEC_7DAY
    for bad in ({"field": "made_up"}, {"value": "abc"}, {"value": "250"}, {"verification_status": "guess"},
                {"value": ""}):
        with pytest.raises(ValueError):
            fd.ObservationIn(**({"ticker": "VMFXX", "field": "sec_yield_7d_pct", "value": "4",
                                 "as_of_date": "2026-12-16", "source": "MANUAL", "source_reference": "x"} | bad))


# ------------------------------------------------------------------------------- storage, idempotency, history

def test_store_idempotent_conflicts_and_append_only(conn):
    s = snap("IEF")
    first = fd.store_snapshot(conn, s, AT)
    assert first["observations"].new == len(s.observations) and first["return_index"].new == 36
    again = fd.store_snapshot(conn, snap("IEF"), AT + timedelta(hours=1))
    assert all(c.new == 0 and c.conflicts == 0 for c in again.values())
    o = obs(s)["sec_yield_30d_pct"]
    revised = o.model_copy(update={"value": "4.80"})
    assert fd.record_observation(conn, revised, AT + timedelta(hours=2)) == "conflicts"
    assert fd.conflict_count(conn, "IEF") == 1
    rows = conn.execute("SELECT value FROM fund_observations WHERE ticker='IEF' "
                        "AND field='sec_yield_30d_pct'").fetchall()
    assert sorted(r[0] for r in rows) == ["4.5123", "4.80"]  # both kept, nothing overwritten
    assert fd.latest_observations(conn, "IEF")["sec_yield_30d_pct"].value == "4.80"  # most recent retrieval
    for table in ("fund_observations", "fund_return_index", "fund_distributions", "fund_breakdowns"):
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(f"UPDATE {table} SET source='X'")


def test_csv_imports_need_provenance_and_skip_blanks(conn):
    counts = fund_ingest.import_prices(conn, "VGIT", "date,value\n2026-12-15,58.10\n2026-12-16,\n2026-12-17,58.20\n",
                                       "nav", "VANGUARD", "issuer page, copied by hand", AT)
    assert counts.new == 2  # the blank 2026-12-16 stays missing
    assert fund_ingest.import_prices(conn, "VGIT", "date,value\n2026-12-15,58.10\n", "nav", "VANGUARD", "x",
                                     AT).new == 0
    with pytest.raises(ValueError):
        fund_ingest.import_prices(conn, "VGIT", "date,value\n2026-12-15,1\n", "nav", "", "", AT)
    with pytest.raises(ValueError, match="columns"):
        fund_ingest.import_distributions(conn, "VGIT", "when,amount\n", "VANGUARD", "x", AT)


# ---------------------------------------------------------------------------------------------- performance

def S(points, kind="total_return", inception=None, key="X") -> fp.Series:
    return fp.make_series(key, key, kind, [(d, D(v)) for d, v in points], "TEST", inception=inception)


def months(start: date, n: int) -> list[date]:
    return [fp.shift_months(start, i) for i in range(n)]


def test_total_return_index_reinvests_distributions_at_ex_date():
    d = [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8)]
    prices = list(zip(d, [D(100), D(101), D(99), D(100)], strict=True))
    idx, notes = fp.total_return_index(prices, [fd.DistributionRow(d[2], D(1))])
    expected = Fraction(10000)
    exp = [expected]
    for p0, p1, div in ((100, 101, 0), (101, 99, 1), (99, 100, 0)):
        expected = expected * (Fraction(p1) + div) / p0
        exp.append(expected)
    assert all(abs(v - dec(e)) < TOL for (_, v), e in zip(idx, exp, strict=True)) and not notes
    # price return keeps the distribution out: 100 → 100 is 0%, total return is not
    assert prices[-1][1] / prices[0][1] - 1 == 0 and idx[-1][1] > D(10000)


def test_period_returns_annualization_and_inception():
    pts = [(d, 100 * (Fraction(101, 100) ** i)) for i, d in enumerate(months(date(2020, 1, 31), 61))]
    s = fp.make_series("X", "X", "total_return", [(d, dec(v)) for d, v in pts], "T", inception=date(2020, 1, 15))
    t = {r.key: r for r in fp.trailing_returns(s)}
    assert t["1y"].start == date(2024, 1, 31) and abs(t["1y"].total_pct - (D("1.01") ** 12 - 1) * 100) < D("1e-25")
    three = (Fraction(101, 100) ** 36) - 1
    assert abs(t["3y"].total_pct - dec(three) * 100) < D("1e-25")
    # annualized = (1 + R)^(1/3) − 1 = 1.01^12 − 1 exactly
    assert abs(t["3y"].annualized_pct - (D("1.01") ** 12 - 1) * 100) < D("1e-25")
    assert t["5y"].status == "ok" and t["ytd"].start == date(2024, 12, 31)
    late = fp.make_series("Y", "Y", "total_return", [(d, dec(v)) for d, v in pts], "T", inception=date(2022, 6, 1))
    t2 = {r.key: r for r in fp.trailing_returns(late)}
    assert t2["5y"].total_pct is None and "inception 2022-06-01" in t2["5y"].note  # no pre-inception performance
    assert fp.shift_months(date(2024, 2, 29), -12) == date(2023, 2, 28)
    assert fp.shift_months(date(2024, 4, 30), -2) == date(2024, 2, 29)  # month-end stays month-end


def test_volatility_and_max_drawdown():
    p = [D(100)]
    for r in ("0.01", "-0.01", "0.01", "-0.01"):
        p.append(p[-1] * (1 + D(r)))
    pts = list(zip(months(date(2025, 1, 31), 5), p, strict=True))
    # returns ±1%: mean 0, sample variance 4e-4/3; × 12 periods = 16e-4 → 4%
    assert abs(fp.volatility(pts, "monthly") - D(4)) < D("1e-25")
    ds = months(date(2025, 1, 31), 6)
    dd = fp.max_drawdown(list(zip(ds, [D(v) for v in (100, 120, 90, 110, 125, 100)], strict=True)))
    assert dd.depth_pct == D(-25) and (dd.peak_date, dd.trough_date, dd.recovery_date) == (ds[1], ds[2], ds[4])
    assert dd.current_pct == D(-20)
    assert fp.max_drawdown([(ds[0], D(1)), (ds[1], D(2))]).recovery_date is None
    assert fp.volatility(pts[:3], "monthly") is None  # too few returns: missing, not zero


def test_alignment_uses_common_window_and_month_ends():
    daily = S([(date(2026, 1, 1) + timedelta(days=i), 100 + i) for i in range(120)], key="DAILY")
    monthly = S([(d, 50 + i) for i, d in enumerate(months(date(2025, 12, 31), 6))], key="MONTHLY")
    a = fp.align([daily, monthly])
    assert a.frequency == "monthly" and a.dates[0] == date(2026, 1, 31) and a.dates[-1] == date(2026, 4, 30)
    assert all(g[0] == D(10000) for g in a.growth.values())
    # daily rebased: value on 2026-04-30 (index 119) / value on 2026-01-31 (index 30)
    assert abs(a.growth["DAILY"][-1] - D(10000) * D(219) / D(130)) < TOL
    assert abs(a.growth["MONTHLY"][-1] - D(10000) * D(54) / D(51)) < TOL
    assert fp.align([S([(date(2020, 1, 31), 1), (date(2020, 2, 29), 2)]),
                     S([(date(2021, 1, 31), 1), (date(2021, 2, 28), 2)])]) is None


def test_modeled_bill_accrual_closed_form_and_par_roll_sanity():
    d0 = date(2026, 1, 2)
    pts = fm.bill_accrual([(d0, D("5.0")), (d0 + timedelta(days=30), D("4.0")), (d0 + timedelta(days=61), D("3"))])
    exp = Fraction(10000) * (1 + Fraction(5, 100) * Fraction(30, 365)) * (1 + Fraction(4, 100) * Fraction(31, 365))
    assert abs(pts[-1][1] - dec(exp)) < TOL
    flat = fm.par_bond_roll([(date(2026, 1, 30), D(4)), (date(2026, 2, 27), D(4))], 10)
    # unchanged yield: a par bond's dirty price grows at the yield, (1 + y/2)^(2 × 28/365.25)
    assert abs(flat[-1][1] / D(10000) - D("1.02") ** (D(2) * D(28) / D("365.25"))) < D("1e-25")
    up = fm.par_bond_roll([(date(2026, 1, 30), D(4)), (date(2026, 2, 27), D(5))], 10)
    assert up[-1][1] < D(10000) * D("0.94")  # +100 bp on a ~10-year bond: roughly −7.8% before accrual


def test_price_return_series_starts_after_unadjusted_split(conn, settings):
    store_fixtures(conn)
    u = fd.load_universe(settings.root, settings.funds.universe_path)
    s, notes = frs.performance_series(conn, u.funds["BIL"], fd.latest_observations(conn, "BIL"))
    assert s.kind == "price_return" and s.points[0][0] == date(2017, 11, 30)
    assert any("2017-11-30" in n for n in notes) and any("price return" in n.lower() for n in notes)


# ---------------------------------------------------------------------------- conventions, scenarios, taxes

def test_fund_yield_conventions():
    n = cv.normalize(D("4.7831"), cv.SEC_30DAY)
    exp = (1 + Fraction(47831, 1000000) / 2) ** 2 - 1
    assert n.comparability == cv.ESTIMATE and abs(n.value - dec(exp) * 100) < D("1e-25")
    assert "expense" in n.note.lower()  # never subtract the expense ratio again
    for c in (cv.TTM_DISTRIBUTION, cv.DISTRIBUTION_YIELD, cv.PORTFOLIO_YTM):
        u = cv.normalize(D("4.07"), c)
        assert u.comparability == cv.UNSUPPORTED and not u.usable


def test_duration_scenarios_and_tax_treatment(conn, settings):
    store_fixtures(conn)
    desk = frs.build_desk(conn, settings, RETRIEVED, with_modeled=False)
    ief = desk.views["IEF"]
    assert ief.duration.field == "effective_duration_years" and ief.duration.value == "6.54321"
    sc = {x.shift_bps: x.price_change_pct for x in ief.scenarios}
    assert sc[100] == D("-6.54321") and sc[-200] == D("13.08642") and sc[-50] == D("3.271605")
    assert desk.views["BIL"].duration.field == "option_adjusted_duration_years"
    assert desk.views["VMFXX"].scenarios == [] and desk.views["VGIT"].duration is None  # never inferred from name

    p = settings.tax_profile
    bil = desk.views["BIL"].tax  # verified 97.26% US-obligation share
    taxable = 1 - D("97.26") / 100
    assert bil.status == "estimated" and bil.rate == p.federal_ordinary_rate + (p.state_rate + p.local_rate) * taxable \
        + p.niit_rate
    ief_tax = ief.tax  # Treasury fund without a disclosure: range, no point estimate
    assert ief_tax.status == "range" and ief.after_tax_estimate is None
    assert ief_tax.low_rate == p.federal_ordinary_rate + p.niit_rate
    assert ief_tax.high_rate == p.federal_ordinary_rate + p.state_rate + p.local_rate + p.niit_rate
    nyf = desk.views["NYF"]
    assert nyf.tax.status == "range" and nyf.tax.low_rate == 0 and nyf.after_tax_high == nyf.yield_normalized.value
    hyg = desk.views["HYG"]
    assert hyg.tax.status == "estimated" and "simplified_estimate" in hyg.tax.basis
    assert abs(hyg.after_tax_estimate - hyg.yield_normalized.value * (1 - hyg.tax.rate / 100)) < TOL
    assert desk.views["IVV"].tax.status == "not_modeled" and ftx.after_tax(D(1), desk.views["IVV"].tax) == (None,) * 3
    assert all(ftx.CAPITAL_GAINS_NOTE in v.tax.notes for v in (desk.views["BIL"], ief, hyg))


def test_missing_data_stays_missing(conn, settings):
    store_fixtures(conn)
    desk = frs.build_desk(conn, settings, RETRIEVED, with_modeled=False)
    v = desk.views["VMFXX"]
    assert v.yield_obs is None and v.after_tax_low is None and v.series is None and v.expense is None
    assert "standardized yield" in v.quality.missing
    hyg = desk.views["HYG"]
    assert hyg.below_ig_pct is not None and hyg.below_ig_pct > 90
    assert desk.views["IEF"].below_ig_pct == 0  # AA-rated Treasuries; cash and derivatives excluded
    assert desk.views["VGIT"].credit == [] and desk.views["VGIT"].below_ig_pct is None


def test_comparison_and_observations(conn, settings):
    store_fixtures(conn)
    fd.record_observation(conn, fd.ObservationIn(ticker="SHY", field="sec_yield_30d_pct", value="4.6345",
                                                 as_of_date="2026-12-16", source="MANUAL", source_reference="test",
                                                 verification_status="user_reported_unconfirmed"), AT)
    desk = frs.build_desk(conn, settings, RETRIEVED, with_modeled=False)
    comp = frs.compare(desk, ["IEF", "HYG", "VMFXX"])
    assert comp.missing == ["VMFXX"] and comp.aligned.start == date(2023, 12, 31)
    st = comp.stats["IEF"]
    ief_idx = dict(fd.return_index(conn, "IEF").points)
    assert abs(st.total_pct - (ief_idx[date(2026, 11, 30)] / ief_idx[date(2023, 12, 31)] - 1) * 100) < TOL
    found = frs.research_observations(conn, desk, settings)
    pair = [o for o in found if o.kind == "yield_difference" and "HYG" in o.title]
    assert pair and "NOT an option-adjusted" in pair[0].detail
    assert "buy" not in " ".join(o.detail.lower() for o in found).replace("buy or sell", "")


# ------------------------------------------------------------------------------- export, report, web, ladder

def test_fund_research_export_contract(conn, settings):
    from fixed_income_lab.exports import fund_research as fx

    store_fixtures(conn)
    desk = frs.build_desk(conn, settings, RETRIEVED, with_modeled=False)
    path = fx.write_export(desk, frs.research_observations(conn, desk, settings), AT, settings.exports_dir)
    data = json.loads(path.read_text())
    jsonschema.validate(data, fx.json_schema())
    assert data["schema_version"] == "1.0" and data["research_only"] is True and data["ranked"] is False
    assert data["acquisition_eligible"] is False and all(f["acquisition_eligible"] is False for f in data["funds"])
    assert [f["ticker"] for f in data["funds"]] == list(desk.views)  # universe order, never sorted by yield
    v = {f["ticker"]: f for f in data["funds"]}
    assert v["VMFXX"]["standardized_yield"] is None and v["VMFXX"]["expense_ratio_pct"] is None  # null, not "0"
    assert v["IEF"]["standardized_yield"]["convention"] == cv.SEC_30DAY
    assert v["IEF"]["rate_scenarios"]["rows"][3] == {"shift_bps": 50, "estimated_price_change_pct": "-3.2716"}
    assert v["BIL"]["tax"]["status"] == "estimated" and v["IEF"]["tax"]["after_tax_yield_pct"] is None
    assert v["BIL"]["performance"]["series_kind"] == "price_return"
    assert any("illustrative" in w for w in data["warnings"])


def test_committed_fund_schema_matches_model():
    from fixed_income_lab.exports import fund_research as fx

    committed = json.loads((REPO / "schemas" / fx.SCHEMA_FILENAME).read_text())
    assert committed == fx.json_schema(), "regenerate schemas/ with `uv run python scripts/write_schema.py`"


def test_report_fund_section(seeded, settings):
    from fixed_income_lab.reports.daily import build_context, render_markdown, report_dict

    store_fixtures(seeded)
    ctx = build_context(seeded, settings, now=AT)
    rep = report_dict(ctx)
    fr_ = rep["fund_research"]
    assert {r["ticker"] for r in fr_["funds"]} >= {"IEF", "HYG", "BIL"} and fr_["research_only"]
    md = render_markdown(rep)
    assert "## Fixed-income fund research (research only)" in md and "not ranked" in md
    assert "| BIL |" in md and "(range)" in md  # IEF without a tax disclosure


def test_fund_pages_render_and_manual_observation(seeded, settings):
    from fixed_income_lab.web.app import app

    store_fixtures(seeded)
    c = TestClient(app)
    r = c.get("/funds")
    assert r.status_code == 200 and "research watchlist" in r.text and "IEF" in r.text and "VMFXX" in r.text
    assert c.get("/funds?category=high_yield").text.count('href="/funds/') >= 2
    r = c.get("/funds/IEF")
    assert r.status_code == 200 and "6.54321" in r.text and "Estimated price change" in r.text
    assert "-6.54%" in r.text and "Official NAV total returns" not in r.text  # iShares: growth series instead
    assert c.get("/funds/VMFXX").status_code == 200 and c.get("/funds/NOPE").status_code == 404
    r = c.get("/funds/compare?k=IEF&k=HYG&k=model_tbill_3m")
    assert r.status_code == 200 and "Growth of 10,000" in r.text and "not like-for-like" in r.text
    r = c.post("/funds/VMFXX/observe", data={"field": "sec_yield_7d_pct", "value": "3.91", "as_of_date": "2026-12-16",
                                             "source_reference": "test entry", "verification_status":
                                             "user_reported_unconfirmed"}, follow_redirects=False)
    assert r.status_code == 303 and "saved=" in r.headers["location"]
    assert fd.latest_observations(seeded, "VMFXX")["sec_yield_7d_pct"].value == "3.91"
    r = c.post("/funds/VMFXX/observe", data={"field": "sec_yield_7d_pct", "value": "abc", "as_of_date": "2026-12-16",
                                             "source_reference": "x"}, follow_redirects=False)
    assert "error=" in r.headers["location"]


def test_ladder_accessible_capital_includes_rolled_interest():
    """v0.3 follow-up: availability totals are gross, pre-tax and include interest earned by rolled bills, so they
    exceed the sum of the initial bills' first-maturity proceeds. No arithmetic discrepancy."""
    from fixed_income_lab.config import TaxProfile
    from fixed_income_lab.market import freshness as fr
    from fixed_income_lab.research import ladders as L

    start = date(2027, 1, 4)
    ys = {k: L.TermYield(t, D("4.00"), f"SYN_{k}", "SYNTHETIC", start, fr.CURRENT) for k, t in L.TERMS.items()}
    profile = TaxProfile("illustrative_unconfirmed", "test", D("30"), D("5"), D("0"), D("0"), False)
    inp = L.ModelInputs(start=start, horizon_months=12, cash=L.CashRate(D("4.00"), "Synthetic", "published_source"),
                        profile=profile)
    spec = L.StrategySpec("t", "test", "custom_ladder", D(0), (("1m", D(6000)), ("2m", D(6000))), True)
    check = date(2027, 3, 15)  # 4-week bill matured 02-01 and 03-01; 8-week bill matured 03-01
    r = L.simulate(spec, ys, inp, (check,))
    a = r.snapshots[check]
    g28, g56 = 1 + Fraction(4, 100) * Fraction(28, 365), 1 + Fraction(4, 100) * Fraction(56, 365)
    assert abs(a.accessible_if_rolling_stopped - dec(6000 * g28 * g28 + 6000 * g56)) < D("1e-18")
    first_maturity_sum = dec(6000 * g28 + 6000 * g56)
    assert abs(a.accessible_if_rolling_stopped - first_maturity_sum - dec(6000 * g28 * (g28 - 1))) < D("1e-18")


def test_monthly_alignment_does_not_label_an_incomplete_month_with_a_future_date():
    # Independent check: a par bond at an unchanged 4.00% (semiannual) earns exactly (1.02)^2 − 1 = 4.04% a year.
    days = [date(2024, 1, 2) + timedelta(days=i) for i in range((date(2026, 12, 18) - date(2024, 1, 2)).days + 1)]
    bdays = [d for d in days if d.weekday() < 5]
    model = fp.make_series("model_cmt_10y", "m", "modeled_total_return", fm.par_bond_roll([(d, D(4)) for d in bdays],
                                                                                        10), "test")
    nav = fp.make_series("NAV", "n", "price_return", [(d, D(100) + D(i) / 100) for i, d in enumerate(bdays)], "test")
    a = fp.align([model, nav])
    assert a.frequency == "monthly" and a.end == date(2026, 12, 18)
    s = fp.Series("m", "m", "modeled_total_return", a.frequency, tuple(zip(a.dates, a.growth["model_cmt_10y"],
                                                                            strict=True)), "test")
    st = fp.range_stats(s, a.start, a.end)
    assert abs(st.annualized_pct - D("4.04")) < D("0.005")
