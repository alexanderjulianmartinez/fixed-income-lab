"""v0.5 credit market intelligence tests.

Every credit value in this file is SYNTHETIC (FRED CSV format, labelled synthetic). Real ICE BofA and Moody's data are
licensed for internal use and are never committed to the repository. Expected values are derived independently
(closed forms written out in the comments), not by calling the code under test.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
from conftest import LAST_DAY, NOW, business_days
from fastapi.testclient import TestClient

from fixed_income_lab.config import load_settings
from fixed_income_lab.exports import credit_research as crx
from fixed_income_lab.market import credit_ingest as ci
from fixed_income_lab.market import credit_series as cs
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.research import credit as cr
from fixed_income_lab.research import credit_premium as cp
from fixed_income_lab.research import credit_scenarios as csn
from fixed_income_lab.research import fund_performance as fp
from fixed_income_lab.sources.base import FetchResult, SeriesUnavailable, SourceError
from fixed_income_lab.sources.fred import parse_csv

REPO = Path(__file__).resolve().parents[1]
SYN = "synthetic://tests/test_credit"
AT = datetime(2026, 12, 16, 22, 0, tzinfo=UTC)
D = Decimal


# --------------------------------------------------------------------------------------------- helpers

def synthetic_csv(series_id: str, rows: list[tuple[date, str]]) -> str:
    """SYNTHETIC values in FRED's fredgraph.csv layout (blank = date published without a value)."""
    return "observation_date," + series_id + "\n" + "".join(f"{d.isoformat()},{v}\n" for d, v in rows)


class FakeFred:
    transport = "test"

    def __init__(self, texts: dict[str, str]):
        self.texts = texts
        self.calls: list[tuple[str, date | None]] = []

    def fetch(self, series_id: str, start: date | None = None) -> FetchResult:
        self.calls.append((series_id, start))
        if series_id not in self.texts:
            raise SeriesUnavailable(f"{series_id}: HTTP 404")
        text = self.texts[series_id]
        if text == "403":
            raise SourceError(f"{series_id}: HTTP 403")
        obs = [o for o in parse_csv(text, series_id) if start is None or o.observation_date >= start]
        return FetchResult(series_id, obs, f"{SYN}/{series_id}", "test")


def synthetic_source_value(spec: cs.CreditSeries, i: int, n: int) -> Decimal:
    """Deterministic SYNTHETIC source-unit value: a base by metric and grade plus a small trend."""
    base = {cs.OAS: D("1.00"), cs.EFFECTIVE_YIELD: D("5.00"), cs.YIELD: D("6.00"), cs.YIELD_SPREAD: D("1.50"),
            cs.TOTAL_RETURN_INDEX: D("400.00")}[spec.metric]
    if spec.grade == cs.HIGH_YIELD and spec.metric in (cs.OAS, cs.EFFECTIVE_YIELD):
        base += D("2.00")
    if spec.series_id in ("BAMLH0A3HYC", "BAMLH0A3HYCEY"):
        base += D("6.00")
    if spec.series_id == "DBAA":
        base += D("0.50")
    return base + D(i - n) * D("0.001")


def seed_credit(conn: sqlite3.Connection, n: int = 300, end: date = LAST_DAY) -> list[date]:
    days = business_days(end, n)
    ci.register(conn)
    for spec in cs.CREDIT_SERIES:
        ci.upsert(conn, spec, [(d, synthetic_source_value(spec, i, n)) for i, d in enumerate(days)], SYN, AT)
    conn.commit()
    return days


def pts(values: list[str | int], start: date = date(2026, 1, 1)) -> list[cr.Point]:
    return [(start + timedelta(days=i), D(str(v))) for i, v in enumerate(values)]


# ------------------------------------------------------------------------------------- parsing and units

def test_synthetic_csv_parsing_missing_and_unit_conversion():
    text = synthetic_csv("BAMLC0A0CM", [(date(2026, 12, 14), "0.99"), (date(2026, 12, 15), ""),
                                       (date(2026, 12, 16), ".")])
    rows = parse_csv(text, "BAMLC0A0CM")
    assert [r.value for r in rows] == [D("0.99"), None, None]  # blank and "." are missing, never zero
    ig, ey, tr, spread = (cs.get(x) for x in ("BAMLC0A0CM", "BAMLC0A0CMEY", "BAMLHYH0A0HYM2TRIV", "BAA10Y"))
    assert ig.canonical_unit == "bps" and ig.source_unit == "percent"
    assert ci.to_canonical(ig, D("0.99")) == D("99.00")  # 0.99% × 100 = 99 bps
    assert ci.to_canonical(spread, D("1.65")) == D("165.00")
    assert ci.to_canonical(ey, D("5.97")) == D("5.97") and ey.canonical_unit == "percent"
    assert ci.to_canonical(tr, D("1234.5")) == D("1234.5") and tr.canonical_unit == "index"
    assert ci.to_canonical(ig, None) is None
    with pytest.raises(SourceError):
        ci.to_canonical(ig, D("99"))  # 99 percent OAS: a bps value delivered in the wrong unit
    with pytest.raises(SourceError):
        parse_csv("observation_date,DBAA\n2026-01-02,6.5\n", "BAMLC0A0CM")


def test_registry_ids_metrics_and_licensing():
    ids = {s.series_id for s in cs.CREDIT_SERIES}
    for required in ("BAMLC0A0CM", "BAMLC0A0CMEY", "BAMLH0A0HYM2", "BAMLH0A0HYM2EY", "BAMLC0A1CAAA", "BAMLC0A2CAA",
                     "BAMLC0A3CA", "BAMLC0A4CBBB", "BAMLH0A1HYBB", "BAMLH0A2HYB", "BAMLH0A3HYC", "DAAA", "DBAA"):
        assert required in ids
    assert all(s.metric in cs.METRICS for s in cs.CREDIT_SERIES)
    assert all("internal use" in s.licensing for s in cs.CREDIT_SERIES if s.provider == cs.ICE)
    assert cs.get("BAA10Y").metric == cs.YIELD_SPREAD and cs.get("BAMLC0A0CM").metric == cs.OAS
    assert {k for k, *_ in cs.DIFFERENTIALS} == {"hy_minus_ig_oas", "bbb_minus_aaa_oas", "ccc_minus_bb_oas",
                                                 "baa_minus_aaa_yield"}


# ------------------------------------------------------------------- ingestion: idempotency, revisions, missing

def test_ingest_idempotent_revisions_missing_and_append_only(conn):
    spec = cs.get("BAMLC0A0CM")
    rows = [(date(2026, 12, 9), ""), (date(2026, 12, 10), "1.00"), (date(2026, 12, 11), ""),
            (date(2026, 12, 14), "1.02"), (date(2026, 12, 15), "1.05")]
    fake = FakeFred({"BAMLC0A0CM": synthetic_csv("BAMLC0A0CM", rows), "DBAA": "403"})
    specs = (spec, cs.get("DBAA"), cs.get("DAAA"))
    s1 = ci.ingest(conn, fake, "backfill", specs=specs)
    o = {x.series_id: x for x in s1.outcomes}
    assert (o["BAMLC0A0CM"].inserted, o["BAMLC0A0CM"].latest) == (4, date(2026, 12, 15))  # leading blank dropped
    assert o["DBAA"].status == "failed" and "403" in o["DBAA"].error
    assert o["DAAA"].status == "unavailable"
    stored = conn.execute("SELECT observation_date, value, source_value, quality_status FROM credit_observations "
                          "WHERE series_id='BAMLC0A0CM' ORDER BY observation_date").fetchall()
    assert [tuple(r) for r in stored] == [("2026-12-10", "100.00", "1.00", "observed"),
                                          ("2026-12-11", None, None, "missing"),
                                          ("2026-12-14", "102.00", "1.02", "observed"),
                                          ("2026-12-15", "105.00", "1.05", "observed")]
    # second run: nothing changes; refresh starts at latest − 14 days
    s2 = ci.ingest(conn, fake, "refresh", specs=(spec,))
    assert (s2.outcomes[0].inserted, s2.outcomes[0].revised) == (0, 0)
    assert fake.calls[-1] == ("BAMLC0A0CM", date(2026, 12, 1))
    # a revised value is recorded before it replaces the stored one
    fake.texts["BAMLC0A0CM"] = synthetic_csv("BAMLC0A0CM", rows[:-1] + [(date(2026, 12, 15), "1.06")])
    s3 = ci.ingest(conn, fake, "refresh", specs=(spec,))
    assert s3.outcomes[0].revised == 1
    rev = conn.execute("SELECT old_value, new_value, old_source_value, new_source_value "
                       "FROM credit_revisions").fetchone()
    assert tuple(rev) == ("105.00", "106.00", "1.05", "1.06")
    assert cr.load_points(conn, "BAMLC0A0CM")[-1] == (date(2026, 12, 15), D("106.00"))
    assert cr.missing_count(conn, "BAMLC0A0CM") == 1
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM credit_observations")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE credit_revisions SET new_value='0'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM credit_revisions")
    # FRED's rolling window drops old ICE rows: a refresh that no longer returns them keeps what is stored
    fake.texts["BAMLC0A0CM"] = synthetic_csv("BAMLC0A0CM", [(date(2026, 12, 15), "1.06")])
    ci.ingest(conn, fake, "backfill", specs=(spec,))
    assert len(cr.load_points(conn, "BAMLC0A0CM")) == 3


def test_implausible_value_rejects_whole_batch(conn):
    spec = cs.get("BAMLH0A0HYM2")
    fake = FakeFred({"BAMLH0A0HYM2": synthetic_csv("BAMLH0A0HYM2", [(date(2026, 12, 14), "3.70"),
                                                                    (date(2026, 12, 15), "371")])})
    out = ci.ingest(conn, fake, "backfill", specs=(spec,)).outcomes[0]
    assert out.status == "failed" and "plausible" in out.error
    assert cr.load_points(conn, "BAMLH0A0HYM2") == []


# ------------------------------------------------------------------------------------- statistics

def test_changes_by_observation_count():
    p = pts(list(range(100, 200)))  # 100 observations, +1 per observation
    ch = cr.changes(p)
    assert ch[1].change == 1 and ch[5].change == 5 and ch[21].change == 21 and ch[63].change == 63
    assert ch[63].prior_date == p[-64][0] and ch[63].prior_value == D(136)
    assert cr.changes(pts([1, 2, 3]))[5] is None


def test_sample_stats_closed_form_and_short_sample_label():
    p = pts([3, 1, 4, 1, 5])
    st = cr.sample_stats(p)
    # mean 14/5 = 2.8; sorted 1,1,3,4,5 → median 3; latest 5 is the max → percentile 5/5 = 100
    assert st.mean == D("2.8") and st.median == D(3) and st.percentile == D(100)
    assert (st.minimum, st.minimum_date) == (D(1), p[3][0])  # most recent occurrence of the minimum
    # sample std: deviations 0.2,-1.8,1.2,-1.8,2.2 → squares sum 12.8 → var 3.2 → z = 2.2/√3.2
    assert abs(float(st.zscore) - 2.2 / math.sqrt(3.2)) < 1e-12
    assert st.count == 5 and st.short_sample and "short sample" in st.sample_label
    assert cr.percentile_rank(sorted([D(1), D(1), D(3), D(4), D(5)]), D(3)) == D(60)  # 3 of 5 at or below
    assert cr.sample_stats(pts([1])) is None
    long = [(date(2000, 1, 3), D(1)), (date(2015, 1, 2), D(2))]
    assert not cr.sample_stats(long).short_sample


def test_as_of_statistics_have_no_look_ahead():
    base = pts([100, 110, 90, 120, 105, 95, 130, 100])
    cut = base[4][0]
    before = cr.stats_as_of(base, cut)
    future = base + pts([500, 10, 900], base[-1][0] + timedelta(days=1))
    assert cr.stats_as_of(future, cut) == before  # later data cannot change an as-of statistic
    assert before.count == 5 and before.end == cut
    ep = cr.expanding_percentiles(base, min_obs=1)
    assert cr.expanding_percentiles(future, min_obs=1)[:len(base)] == ep
    assert ep[0][1] == D(100) and ep[2][1] == D(100) / 3  # 90 is the lowest of {100, 110, 90}: 1 of 3
    rz = cr.rolling_zscores(future, window=4)
    assert rz[:len(cr.rolling_zscores(base, window=4))] == cr.rolling_zscores(base, window=4)
    # first rolling z: window 100,110,90,120 → mean 105, sample var (25+25+225+225)/3 → z = 15/√(500/3)
    assert abs(float(rz[0][1]) - 15 / math.sqrt(500 / 3)) < 1e-12
    rm = cr.rolling_means(base, window=4)
    assert rm[0] == (base[3][0], D(105)) and len(rm) == 5


def test_differentials_align_on_common_dates_only():
    a = [(date(2026, 1, 2), D("6.50")), (date(2026, 1, 5), D("6.60")), (date(2026, 1, 6), D("6.70"))]
    b = [(date(2026, 1, 2), D("6.00")), (date(2026, 1, 6), D("6.05"))]  # 2026-01-05 missing in b
    assert cr.differential(a, b, D(100)) == [(date(2026, 1, 2), D("50.00")), (date(2026, 1, 6), D("65.00"))]
    oas = cr.differential(pts([125, 130]), pts([48, 50]))
    assert [v for _, v in oas] == [D(77), D(80)]


# ------------------------------------------------------------------------------------------ cycles

def test_cycle_episode_and_withholding_uncovered_windows():
    p = [(date(2020, 1, 2), D(100)), (date(2020, 3, 23), D(400)), (date(2020, 6, 1), D(250)),
         (date(2020, 12, 31), D(150))]
    period = cr.Period("t", "test", date(2020, 1, 1), date(2020, 12, 31))
    ep, why = cr.episode("X", "x", "bps", p, period)
    assert why == "" and (ep.start, ep.peak, ep.peak_date, ep.end) == (D(100), D(400), date(2020, 3, 23), D(150))
    assert ep.widening == 300 and ep.compression == 250 and ep.net == 50
    late = [(date(2023, 12, 19), D(100)), (date(2024, 1, 2), D(110))]
    ep2, why2 = cr.episode("ICE", "ice", "bps", late, period)
    assert ep2 is None and "history not available" in why2  # never estimated before the series starts
    early_end = cr.episode("X", "x", "bps", p[:2], period)
    assert early_end[0] is None and "before the period end" in early_end[1]


def test_cycle_fund_integration_withholds_pre_inception(conn, settings):
    seed_credit(conn)
    desk = cr.build_credit_desk(conn, settings, LAST_DAY)
    s = fp.make_series("LQD", "LQD total return", "total_return",
                       [(date(2019, 12, 31), D(100)), (date(2020, 3, 31), D(90)), (date(2020, 12, 31), D(110))],
                       "synthetic")
    late = fp.make_series("JNK", "JNK price", "price_return", [(date(2021, 1, 29), D(100)), (date(2021, 2, 26), D(99))],
                          "synthetic")
    views = {"LQD": SimpleNamespace(series=s), "JNK": SimpleNamespace(series=late)}
    res = cr.cycle(desk, cr.Period("p", "2020", date(2019, 12, 31), date(2020, 12, 31)), views)
    funds = {t: (st, why) for t, st, why in res.funds}
    assert funds["LQD"][0].total_pct == D(10) and funds["LQD"][0].drawdown.depth_pct == D(-10)
    assert funds["JNK"][0] is None and "after the period start" in funds["JNK"][1]
    assert funds["SHY"][0] is None
    # synthetic ICE data start in 2025: the 2020 window is withheld rather than estimated
    assert all(ep is None for k, ep, _ in res.spreads if k.startswith("BAML"))


# ---------------------------------------------------------------------------------------- premium

def test_expected_loss_residual_breakeven_and_sensitivity():
    r = cp.premium(cp.PremiumInputs(D(371), D(2), D(40), D(10000)))
    assert r.lgd_pct == D(60)
    assert r.expected_loss_bps == D(120)  # 2% × (1 − 0.40) = 1.20% = 120 bps
    assert r.residual_bps == D(251)
    assert r.breakeven_pd_pct.quantize(D("0.0001")) == D("6.1833")  # 3.71% / 0.60
    assert (r.spread_usd, r.expected_loss_usd, r.residual_usd) == (D("371"), D("120"), D("251"))
    grid = cp.sensitivity(cp.PremiumInputs(D(100), D(1), D(40), D(1)), (D(1), D(3)), (D(0), D(50)))
    assert grid == [(D(1), [D(0), D(50)]), (D(3), [D(-200), D(-50)])]  # 100 − pd×(100 − R)
    assert cp.premium(cp.PremiumInputs(D(100), D(1), D(100), D(1))).breakeven_pd_pct is None
    with pytest.raises(ValueError):
        cp.PremiumInputs(D(100), D(120), D(40), D(1))
    assert "not expected profit" in cp.NOT_PROFIT


# --------------------------------------------------------------------------------------- scenarios

def test_combined_scenarios_by_fund_category():
    sc = csn.Scenario("x", "x", D(100), D(50), D(200))
    ig = csn.fund_effect("LQD", "ig_corporate", D(8), "Effective duration", sc)
    # −8 × 0.01 = −8%; −8 × 0.005 = −4%
    assert (ig.rate_effect_pct, ig.spread_effect_pct, ig.total_pct) == (D(-8), D(-4), D(-12))
    assert "approximation" in ig.spread_basis
    hy = csn.fund_effect("HYG", "high_yield", D("3.0"), "Effective duration", sc)
    assert hy.spread_effect_pct == D(-6) and hy.total_pct == D(-9)  # −3 × 0.02
    tsy = csn.fund_effect("IEF", "intermediate_treasury", D(7), "Effective duration", sc)
    assert tsy.spread_effect_pct == 0 and tsy.total_pct == D(-7)
    agg = csn.fund_effect("AGG", "aggregate", D(6), "Effective duration", sc)
    assert agg.rate_effect_pct == D(-6) and agg.spread_effect_pct is None and agg.total_pct is None
    none = csn.fund_effect("XYZ", "ig_corporate", None, "", sc)
    assert none.total_pct is None and "never inferred" in none.notes[0]
    assert csn.fund_effect("SPAXX", "money_market", D(0), "", sc).total_pct is None
    presets = csn.parse_scenarios(list(load_settings(REPO).credit.scenarios))
    rec = next(p for p in presets if p.key == "recession_stress")
    assert (rec.government_bps, rec.ig_spread_bps, rec.hy_spread_bps) == (D(-100), D(100), D(300))


# ---------------------------------------------------------------------------------- desk and observations

def test_desk_and_research_observations(conn, settings):
    days = seed_credit(conn)
    # a synthetic 21-observation HY widening of 60 bps (0.60%) at the end
    hy = cs.get("BAMLH0A0HYM2")
    ci.upsert(conn, hy, [(days[-1], synthetic_source_value(hy, len(days) - 1, len(days)) + D("0.60"))], SYN, AT)
    conn.commit()
    desk = cr.build_credit_desk(conn, settings, LAST_DAY)
    ig = desk.series["BAMLC0A0CM"]
    assert ig.unit == "bps" and ig.latest[1] == (D("1.00") + D(-1) * D("0.001")) * 100
    assert ig.freshness.status == fr.CURRENT and ig.stats.short_sample and ig.stats.count == 300
    hyig = desk.differentials["hy_minus_ig_oas"]
    assert hyig.unit == "bps" and hyig.latest[1] == D("260.000")  # (2.999 + 0.60 − 0.999) × 100
    baa_aaa = desk.differentials["baa_minus_aaa_yield"]
    assert baa_aaa.latest[1] == D("50.000")  # (6.499 − 5.999) × 100
    obs = cr.research_observations(desk, settings)
    titles = " | ".join(o.title for o in obs)
    assert "High-yield OAS widened" in titles and "Investment-grade OAS" not in titles
    wide = next(o for o in obs if o.kind == "relative_level" and o.subject == "BAMLH0A0HYM2")
    assert "short sample" in wide.window and "not a full credit cycle" in wide.limitations
    assert all(o.provenance and o.methodology and o.window for o in obs)
    # stale: nothing stored after 2026-12-15; by 2026-12-22, 4 business days have passed (limit 3)
    later = cr.build_credit_desk(conn, settings, date(2026, 12, 22))
    stale = [o for o in cr.research_observations(later, settings) if o.kind == "data_quality"]
    assert stale and "stale" in stale[0].title


# ------------------------------------------------------------------------------ report, export and pages

def test_report_export_schema_and_pages(seeded, settings):
    from fixed_income_lab.reports.daily import build_context, render_markdown, report_dict

    seed_credit(seeded)
    ctx = build_context(seeded, settings, NOW)
    rep = report_dict(ctx)
    assert rep["schema_version"] == "1.4" and rep["credit_research"]["research_only"] is True
    md = render_markdown(rep)
    assert "## Credit market research (research only)" in md and "not a full credit cycle" in md
    data = crx.build_export(ctx.credit, ctx.credit_observations, settings, NOW,
                            ctx.funds.views if ctx.funds else None).model_dump(mode="json")
    schema = json.loads((REPO / "schemas" / crx.SCHEMA_FILENAME).read_text())
    assert schema == crx.json_schema()  # committed schema is current
    jsonschema.validate(data, schema)
    assert data["executable"] is False and data["acquisition_eligible"] is False and data["research_only"] is True
    assert "internal use" in data["licensing_notice"]
    assert set(data["hypothetical"]) == {"note", "credit_premium_example", "scenarios", "scenario_method"}
    assert all(s["hypothetical"] is True for s in data["hypothetical"]["scenarios"])
    ex = data["hypothetical"]["credit_premium_example"]
    assert ex["assumption_basis"] == "user_assumption" and ex["spread_source"].startswith("observed")
    b = {x["id"]: x for x in data["observed"]["benchmarks"]}
    assert b["BAMLC0A0CM"]["unit"] == "bps" and b["BAMLC0A0CM"]["source_unit"] == "percent"
    assert b["BAMLC0A0CM"]["statistics"]["short_sample"] is True
    # the three existing contracts are untouched
    for name in ("market_benchmarks.v1.schema.json", "capital_alternatives.v1.schema.json",
                 "fund_research.v1.schema.json"):
        assert (REPO / "schemas" / name).exists()
    client = TestClient(__import__("fixed_income_lab.web.app", fromlist=["app"]).app)
    for url, text in (("/credit", "Credit market intelligence"), ("/credit/cycles?period=pandemic_2020", "withheld"),
                      ("/credit/tools", "Residual spread"),
                      ("/credit/tools?scenario=custom&gov=50&ig=10&hy=40", "Custom"),
                      ("/credit/tools?pd=abc", "invalid")):
        r = client.get(url)
        assert r.status_code == 200 and text in r.text, url
    page = client.get("/credit").text.lower()
    assert not any(w in page for w in ("you should buy", "recommend buying", "strong buy", "sell now"))
    assert "not buying signals" in page


def test_study_sections_and_omit_licensed(conn, settings):
    from fixed_income_lab.research.credit_study import OMITTED, credit_sections, distressed_outcomes, waterfall

    seed_credit(conn)
    desk = cr.build_credit_desk(conn, settings, LAST_DAY)
    full = "\n".join(credit_sections(desk, settings))
    omit = "\n".join(credit_sections(desk, settings, omit_licensed=True))
    for n in range(28, 44):
        assert f"## {n}. " in full and f"## {n}. " in omit
    hy_latest = desk.series["BAMLH0A0HYM2"].latest
    assert f"{hy_latest[1]:,.0f} bps ({hy_latest[0]})" in full
    assert str(hy_latest[0]) not in omit and OMITTED in omit  # no licensed observed values in the committed copy
    assert "**Hypothetical" in omit
    # absolute priority: value 70 over claims 40/50/20 → 40 (100%), 30 (60%), 0
    assert waterfall(D(70), [("s", D(40)), ("u", D(50)), ("j", D(20))]) == [
        ("s", D(40), D(100)), ("u", D(30), D(60)), ("j", D(0), D(0))]
    # bought at 40: par + 8 coupon → 68/40 = +170%; recovery 20 → −50%
    assert distressed_outcomes(D(40), D(8), (D(20),)) == [("repaid at par with one coupon", D(170)),
                                                         ("default, recovery 20", D(-50))]


def test_committed_study_guide_has_no_licensed_values():
    text = (REPO / "docs" / "study-guide.md").read_text()
    part4 = text.split("# Part 4 — Corporate credit", 1)[1]
    assert OMITTED_MARK in part4
    assert "**Observed (ICE BofA" not in part4 and "**Observed (Moody's" not in part4


OMITTED_MARK = "omitted from this committed copy"
