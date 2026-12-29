"""Ingestion: parsing official responses, missing data, idempotency, coverage, unavailable series."""

import json
from datetime import date
from decimal import Decimal

import httpx
import pytest
from conftest import FIXTURES

from fixed_income_lab.market.ingest import ingest
from fixed_income_lab.market.series import get
from fixed_income_lab.sources.fred import FredClient, SeriesUnavailable, SourceError, parse_api_json, parse_csv
from fixed_income_lab.storage import db

CSV = (FIXTURES / "fred_csv_layout_synthetic.csv").read_text()


def test_parse_csv_preserves_missing_holiday_row():
    obs = parse_csv(CSV, "DFII10")
    assert len(obs) == 8
    thanksgiving = next(o for o in obs if o.observation_date == date(2026, 11, 26))
    assert thanksgiving.value is None  # missing is not zero
    assert obs[0].value == Decimal("1.50") and isinstance(obs[0].value, Decimal)


def test_parse_api_json_dot_is_missing():
    obs = parse_api_json(json.loads((FIXTURES / "fred_api_layout_synthetic.json").read_text()), "DGS10")
    assert [o.value for o in obs] == [Decimal("3.10"), Decimal("3.05"), None, Decimal("3.08")]


def test_parse_rejects_html_and_wrong_series():
    with pytest.raises(SourceError):
        parse_csv("<!DOCTYPE html><html>", "DGS10")
    with pytest.raises(SourceError):
        parse_csv(CSV, "DGS10")


def _client(handler) -> FredClient:
    return FredClient(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_404_means_unavailable_and_api_key_never_stored(conn):
    def handler(request):
        if request.url.params.get("series_id") == "DGS2MO":
            return httpx.Response(400, text="Bad Request.  The series does not exist.")
        return httpx.Response(200, content=(FIXTURES / "fred_api_layout_synthetic.json").read_bytes())

    client = FredClient(api_key="SECRET123", client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(SeriesUnavailable):
        client.fetch("DGS2MO")
    res = client.fetch("DGS10")
    assert "SECRET123" not in res.source_reference and "api_key" not in res.source_reference


def test_ingest_idempotent_and_records_revisions(conn):
    body = {"text": CSV}
    client = _client(lambda r: httpx.Response(200, text=body["text"]))
    spec = (get("DFII10"),)
    first = ingest(conn, client, "backfill", specs=spec)
    assert first.outcomes[0].inserted == 8 and first.outcomes[0].latest == date(2026, 12, 1)
    second = ingest(conn, client, "backfill", specs=spec)
    assert second.outcomes[0].inserted == 0 and second.outcomes[0].revised == 0
    assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 8
    # missing row preserved as missing, not dropped and not zero
    row = conn.execute("SELECT value, quality_status FROM observations WHERE observation_date='2026-11-26'").fetchone()
    assert row["value"] is None and row["quality_status"] == "missing"
    # numerically equal text ("1.500") is not a revision; a changed value is
    body["text"] = CSV.replace("2026-11-20,1.50", "2026-11-20,1.500").replace("2026-12-01,1.60", "2026-12-01,1.62")
    third = ingest(conn, client, "backfill", specs=spec)
    assert third.outcomes[0].revised == 1
    rev = conn.execute("SELECT old_value, new_value FROM observation_revisions").fetchall()
    assert [(r[0], r[1]) for r in rev] == [("1.60", "1.62")]


def test_coverage_preserves_dates_and_counts(conn):
    ingest(conn, _client(lambda r: httpx.Response(200, text=CSV)), "backfill",
           specs=(get("DFII10"),))
    cov = {c["series_id"]: c for c in db.coverage(conn)}["DFII10"]
    assert (cov["first_observed"], cov["last_observed"]) == ("2026-11-20", "2026-12-01")
    assert (cov["observed_count"], cov["missing_count"]) == (7, 1)
    # no weekend dates were manufactured
    dates = [r[0] for r in conn.execute("SELECT observation_date FROM observations")]
    assert all(date.fromisoformat(d).weekday() < 5 for d in dates)


def test_unavailable_series_marked_and_skipped_on_refresh(conn):
    client = _client(lambda r: httpx.Response(404, text="<html>Error</html>"))
    s = ingest(conn, client, "backfill", specs=(get("DGS4MO"),))
    assert s.outcomes[0].status == "unavailable"
    avail = conn.execute("SELECT availability FROM series WHERE series_id='DGS4MO'").fetchone()[0]
    assert avail == "unavailable"
    r = ingest(conn, client, "refresh", specs=(get("DGS4MO"),))
    assert r.outcomes[0].status == "skipped"


def test_source_failure_recorded_not_hidden(conn):
    s = ingest(conn, _client(lambda r: httpx.Response(500)), "refresh", specs=(get("DGS10"),))
    assert s.failures and s.outcomes[0].status == "failed"
    run = db.last_runs(conn)["DGS10"]
    assert run["status"] == "failed" and "500" in run["error"]


def test_refresh_requests_from_latest_minus_lookback(conn):
    seen = []

    def handler(request):
        seen.append(request.url.params.get("cosd"))
        return httpx.Response(200, text=CSV)

    client = _client(handler)
    ingest(conn, client, "backfill", specs=(get("DFII10"),))
    ingest(conn, client, "refresh", lookback_days=14, specs=(get("DFII10"),))
    assert seen == [None, "2026-11-17"]
