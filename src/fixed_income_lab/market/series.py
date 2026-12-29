"""Registry of supported Treasury benchmark series, per source.

A *benchmark* (e.g. `us_treasury_3m`) is a category + maturity. Each benchmark can have one series per
source: the official US Treasury daily par yield curve (`TSY_*`) and FRED's copy of the same H.15 /
Treasury data (`DGS*`, `DFII*`). Series ids are unique across sources; observations are stored per
source and never merged.

These are Treasury par / constant-maturity benchmark yields interpolated by the US Treasury from the
on-the-run curve. They are NOT quotes for any purchasable security.
"""

from __future__ import annotations

from dataclasses import dataclass

NOMINAL = "nominal_treasury_cmt"
REAL = "real_treasury_cmt"

NOMINAL_CONVENTION = "constant_maturity_par_yield"
REAL_CONVENTION = "constant_maturity_real_par_yield"
UNIT_PERCENT = "percent"

FRED = "FRED"
US_TREASURY = "US_TREASURY"
# Current market reporting prefers the official source when it is at least as recent.
SOURCE_PREFERENCE = (US_TREASURY, FRED)
SOURCE_LABELS = {US_TREASURY: "US Treasury (official)", FRED: "FRED"}
TREASURY_RATES_PAGE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates"


@dataclass(frozen=True)
class SeriesSpec:
    series_id: str
    category: str
    maturity_months: int
    source: str = "FRED"

    @property
    def is_real(self) -> bool:
        return self.category == REAL

    @property
    def yield_convention(self) -> str:
        return REAL_CONVENTION if self.is_real else NOMINAL_CONVENTION

    @property
    def unit(self) -> str:
        return UNIT_PERCENT

    @property
    def maturity_years(self) -> float:
        return self.maturity_months / 12

    @property
    def tenor_label(self) -> str:
        m = self.maturity_months
        return f"{m}M" if m < 12 else f"{m // 12}Y"

    @property
    def benchmark_id(self) -> str:
        kind = "us_treasury_real" if self.is_real else "us_treasury"
        return f"{kind}_{self.tenor_label.lower()}"

    @property
    def label(self) -> str:
        return f"{self.tenor_label} {'real' if self.is_real else 'Treasury'} par yield"

    @property
    def source_url(self) -> str:
        if self.source == US_TREASURY:
            kind = "daily_treasury_real_yield_curve" if self.is_real else "daily_treasury_yield_curve"
            return (f"{TREASURY_RATES_PAGE}/TextView?type={kind}")
        return f"https://fred.stlouisfed.org/series/{self.series_id}"


NOMINAL_SERIES: tuple[SeriesSpec, ...] = (
    SeriesSpec("DGS1MO", NOMINAL, 1),
    SeriesSpec("DGS2MO", NOMINAL, 2),
    SeriesSpec("DGS3MO", NOMINAL, 3),
    SeriesSpec("DGS4MO", NOMINAL, 4),
    SeriesSpec("DGS6MO", NOMINAL, 6),
    SeriesSpec("DGS1", NOMINAL, 12),
    SeriesSpec("DGS2", NOMINAL, 24),
    SeriesSpec("DGS3", NOMINAL, 36),
    SeriesSpec("DGS5", NOMINAL, 60),
    SeriesSpec("DGS7", NOMINAL, 84),
    SeriesSpec("DGS10", NOMINAL, 120),
    SeriesSpec("DGS20", NOMINAL, 240),
    SeriesSpec("DGS30", NOMINAL, 360),
)

REAL_SERIES: tuple[SeriesSpec, ...] = (
    SeriesSpec("DFII5", REAL, 60),
    SeriesSpec("DFII7", REAL, 84),
    SeriesSpec("DFII10", REAL, 120),
    SeriesSpec("DFII20", REAL, 240),
    SeriesSpec("DFII30", REAL, 360),
)

FRED_SERIES: tuple[SeriesSpec, ...] = NOMINAL_SERIES + REAL_SERIES


def _tsy_id(category: str, months: int) -> str:
    tenor = f"{months}M" if months < 12 else f"{months // 12}Y"
    return f"TSY_{'REAL_' if category == REAL else ''}{tenor}"


TREASURY_NOMINAL_SERIES: tuple[SeriesSpec, ...] = tuple(
    SeriesSpec(_tsy_id(NOMINAL, s.maturity_months), NOMINAL, s.maturity_months, US_TREASURY) for s in NOMINAL_SERIES)
TREASURY_REAL_SERIES: tuple[SeriesSpec, ...] = tuple(
    SeriesSpec(_tsy_id(REAL, s.maturity_months), REAL, s.maturity_months, US_TREASURY) for s in REAL_SERIES)
TREASURY_SERIES: tuple[SeriesSpec, ...] = TREASURY_NOMINAL_SERIES + TREASURY_REAL_SERIES

ALL_SERIES: tuple[SeriesSpec, ...] = TREASURY_SERIES + FRED_SERIES
BY_ID: dict[str, SeriesSpec] = {s.series_id: s for s in ALL_SERIES}


def benchmark_ids(category: str | None = None) -> list[str]:
    """Benchmark ids in maturity order (one per category + maturity)."""
    seen: dict[str, None] = {}
    for s in sorted(ALL_SERIES, key=lambda x: (x.category, x.maturity_months)):
        if category is None or s.category == category:
            seen.setdefault(s.benchmark_id)
    return list(seen)


def specs_for(benchmark_id: str) -> list[SeriesSpec]:
    """Source series for a benchmark, in source preference order."""
    specs = [s for s in ALL_SERIES if s.benchmark_id == benchmark_id]
    if not specs:
        raise KeyError(f"unknown benchmark {benchmark_id!r}")
    return sorted(specs, key=lambda s: SOURCE_PREFERENCE.index(s.source))


def series_for(benchmark_id: str, source: str) -> SeriesSpec | None:
    return next((s for s in ALL_SERIES if s.benchmark_id == benchmark_id and s.source == source), None)


def get(series_id: str) -> SeriesSpec:
    try:
        return BY_ID[series_id]
    except KeyError:
        raise KeyError(f"unknown series {series_id!r}") from None
