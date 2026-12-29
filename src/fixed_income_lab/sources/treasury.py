"""Official US Treasury daily interest rate data (home.treasury.gov).

Datasets (CSV download of the "Daily Treasury Rates" pages):
- daily_treasury_yield_curve        Daily Treasury Par Yield Curve Rates, 1990-01-02 onward.
- daily_treasury_real_yield_curve   Daily Treasury Par Real Yield Curve Rates, 2003-01-02 onward.

URL: .../daily-treasury-rates.csv/{year|all}/all?type={dataset}&field_tdr_date_value={year|all}&page&_format=csv
Rows are business days, newest first, dates MM/DD/YYYY. The column set grows over time (2 Mo added
2018-10, 4 Mo 2022-10, 1.5 Month 2025); a blank cell means no value was published for that maturity.
Treasury publishes each day's curve in the afternoon of the same business day; availability is
whatever the file actually contains when fetched.

One dataset response serves every maturity, so responses are cached per client instance.
The 1.5-month column is not part of the configured universe and is ignored.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime

import httpx

from fixed_income_lab.market.series import get
from fixed_income_lab.sources.base import (
    USER_AGENT,
    FetchResult,
    Pacer,
    RawObservation,
    SeriesUnavailable,
    SourceError,
    parse_value,
)

BASE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv"
NOMINAL_DATASET = "daily_treasury_yield_curve"
REAL_DATASET = "daily_treasury_real_yield_curve"

# Header text → maturity in months, per dataset.
NOMINAL_COLUMNS = {"1 Mo": 1, "2 Mo": 2, "3 Mo": 3, "4 Mo": 4, "6 Mo": 6, "1 Yr": 12, "2 Yr": 24, "3 Yr": 36,
                   "5 Yr": 60, "7 Yr": 84, "10 Yr": 120, "20 Yr": 240, "30 Yr": 360}
REAL_COLUMNS = {"5 YR": 60, "7 YR": 84, "10 YR": 120, "20 YR": 240, "30 YR": 360}
IGNORED_COLUMNS = {"1.5 Month"}


def dataset_url(dataset: str, year: int | str) -> str:
    return f"{BASE}/{year}/all?type={dataset}&field_tdr_date_value={year}&page&_format=csv"


def parse_dataset(text: str, dataset: str) -> dict[int, list[RawObservation]]:
    """Parse a dataset CSV into maturity_months → observations (ascending by date)."""
    if text.lstrip().startswith("<"):
        raise SourceError("expected CSV, got HTML")
    reader = csv.reader(io.StringIO(text))
    header = [h.strip() for h in next(reader, [])]
    if not header or header[0] != "Date":
        raise SourceError(f"unexpected Treasury CSV header {header[:3]!r}")
    mapping = NOMINAL_COLUMNS if dataset == NOMINAL_DATASET else REAL_COLUMNS
    unknown = [h for h in header[1:] if h not in mapping and h not in IGNORED_COLUMNS]
    if unknown:
        raise SourceError(f"unrecognized Treasury columns {unknown!r}")
    cols = {i: mapping[h] for i, h in enumerate(header) if h in mapping}
    out: dict[int, list[RawObservation]] = {m: [] for m in cols.values()}
    for row in reader:
        if not row or not row[0].strip():
            continue
        d = datetime.strptime(row[0].strip(), "%m/%d/%Y").date()
        for i, months in cols.items():
            raw = row[i] if i < len(row) else ""
            out[months].append(RawObservation(d, parse_value(raw), raw))
    for obs in out.values():
        obs.sort(key=lambda o: o.observation_date)
    return out


class TreasuryClient:
    source = "US_TREASURY"
    transport = "treasury_csv"

    def __init__(self, timeout: float = 60.0, client: httpx.Client | None = None, pause_seconds: float = 0.0,
                 today: date | None = None):
        self.client = client or httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT},
                                             follow_redirects=True)
        self.pacer = Pacer(pause_seconds)
        self.today = today
        self._cache: dict[tuple[str, int | str], dict[int, list[RawObservation]] | SourceError] = {}

    def _dataset(self, dataset: str, year: int | str) -> tuple[dict[int, list[RawObservation]], str]:
        url = dataset_url(dataset, year)
        key = (dataset, year)
        if key not in self._cache:
            self.pacer.wait()
            try:
                resp = self.client.get(url)
                if resp.status_code == 404:
                    raise SeriesUnavailable(f"Treasury returned 404 for {dataset} {year}")
                if resp.status_code != 200:
                    raise SourceError(f"Treasury {dataset} {year}: HTTP {resp.status_code}")
                self._cache[key] = parse_dataset(resp.text, dataset)
            except httpx.HTTPError as exc:
                self._cache[key] = SourceError(f"Treasury {dataset} {year}: request failed: {exc}")
            except SourceError as exc:
                self._cache[key] = exc
        cached = self._cache[key]
        if isinstance(cached, SourceError):
            raise cached
        return cached, url

    def fetch(self, series_id: str, start: date | None = None) -> FetchResult:
        spec = get(series_id)
        dataset = REAL_DATASET if spec.is_real else NOMINAL_DATASET
        if start is None:
            data, ref = self._dataset(dataset, "all")
            obs = data.get(spec.maturity_months)
            if obs is None:
                raise SeriesUnavailable(f"{series_id}: no {spec.tenor_label} column in Treasury {dataset}")
            return FetchResult(series_id, list(obs), ref, self.transport)
        end_year = (self.today or date.today()).year
        obs, refs, seen_column = [], [], False
        for year in range(start.year, end_year + 1):
            data, ref = self._dataset(dataset, year)
            refs.append(ref)
            if spec.maturity_months in data:
                seen_column = True
                obs.extend(o for o in data[spec.maturity_months] if o.observation_date >= start)
        if not seen_column:
            raise SeriesUnavailable(f"{series_id}: no {spec.tenor_label} column in Treasury {dataset} "
                                    f"{start.year}-{end_year}")
        return FetchResult(series_id, obs, " ; ".join(refs), self.transport)
