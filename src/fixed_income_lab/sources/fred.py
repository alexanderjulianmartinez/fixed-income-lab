"""FRED (Federal Reserve Bank of St. Louis) observation adapter.

Two transports for the same official data:
- FRED API (`api.stlouisfed.org/fred/series/observations`) when FRED_API_KEY is configured.
- FRED's public graph CSV download (`fred.stlouisfed.org/graph/fredgraph.csv`) otherwise; it needs
  no key. One series per request: a multi-series CSV unions dates and would fabricate blank rows.

FRED publishes holiday rows with no value ("." in the API, empty in the CSV). They are kept as
missing observations, never dropped silently and never converted to zero.
"""

from __future__ import annotations

import csv
import io
from datetime import date

import httpx

from fixed_income_lab.sources.base import (
    USER_AGENT,
    FetchResult,
    Pacer,
    RawObservation,
    SeriesUnavailable,
    SourceError,
)
from fixed_income_lab.sources.base import parse_value as _parse_value

__all__ = ["FredClient", "FetchResult", "RawObservation", "SeriesUnavailable", "SourceError", "parse_api_json",
           "parse_csv"]

API_URL = "https://api.stlouisfed.org/fred/series/observations"
CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"


def parse_csv(text: str, series_id: str) -> list[RawObservation]:
    stripped = text.lstrip()
    if stripped.startswith("<"):
        raise SourceError("expected CSV, got HTML")
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or len(header) < 2:
        raise SourceError("empty CSV response")
    date_col = header[0].strip().lower()
    if date_col not in ("observation_date", "date") or header[1].strip() != series_id:
        raise SourceError(f"unexpected CSV header {header!r} for {series_id}")
    out: list[RawObservation] = []
    for row in reader:
        if not row or not row[0].strip():
            continue
        out.append(RawObservation(date.fromisoformat(row[0].strip()), _parse_value(row[1]), row[1]))
    return out


def parse_api_json(payload: dict, series_id: str) -> list[RawObservation]:
    if "observations" not in payload:
        msg = payload.get("error_message") or "missing 'observations'"
        raise SourceError(f"FRED API error for {series_id}: {msg}")
    return [
        RawObservation(date.fromisoformat(o["date"]), _parse_value(o["value"]), o["value"])
        for o in payload["observations"]
    ]


class FredClient:
    source = "FRED"

    def __init__(self, api_key: str | None = None, timeout: float = 60.0, client: httpx.Client | None = None,
                 pause_seconds: float = 0.0):
        self.api_key = api_key
        self.pacer = Pacer(pause_seconds)
        self.client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )

    @property
    def transport(self) -> str:
        return "fred_api" if self.api_key else "fred_csv"

    def fetch(self, series_id: str, start: date | None = None) -> FetchResult:
        if self.api_key:
            return self._fetch_api(series_id, start)
        return self._fetch_csv(series_id, start)

    def _fetch_csv(self, series_id: str, start: date | None) -> FetchResult:
        params = {"id": series_id}
        if start:
            params["cosd"] = start.isoformat()
        self.pacer.wait()
        try:
            resp = self.client.get(CSV_URL, params=params)
        except httpx.HTTPError as exc:
            raise SourceError(f"{series_id}: request failed: {exc}") from exc
        ref = str(resp.request.url)
        if resp.status_code == 404:
            raise SeriesUnavailable(f"{series_id}: FRED returned 404 (series not published)")
        if resp.status_code != 200:
            raise SourceError(f"{series_id}: HTTP {resp.status_code}")
        obs = parse_csv(resp.text, series_id)
        if start:  # defensive: never keep rows before the requested start
            obs = [o for o in obs if o.observation_date >= start]
        return FetchResult(series_id, obs, ref, "fred_csv")

    def _fetch_api(self, series_id: str, start: date | None) -> FetchResult:
        params = {"series_id": series_id, "file_type": "json", "api_key": self.api_key}
        if start:
            params["observation_start"] = start.isoformat()
        self.pacer.wait()
        try:
            resp = self.client.get(API_URL, params=params)
        except httpx.HTTPError as exc:
            raise SourceError(f"{series_id}: request failed: {exc}") from exc
        public = {k: v for k, v in params.items() if k != "api_key"}
        ref = str(httpx.URL(API_URL, params=public))
        if resp.status_code in (400, 404) and "does not exist" in resp.text:
            raise SeriesUnavailable(f"{series_id}: FRED API reports the series does not exist")
        if resp.status_code != 200:
            raise SourceError(f"{series_id}: HTTP {resp.status_code}")
        return FetchResult(series_id, parse_api_json(resp.json(), series_id), ref, "fred_api")
