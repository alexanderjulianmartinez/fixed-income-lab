"""Registry of credit market benchmark series (all retrieved from FRED; v0.5).

Metrics are never interchangeable:

* ``oas`` — option-adjusted spread of an ICE BofA index over the spot Treasury curve. FRED publishes it in percent;
  it is stored in **basis points** (percent × 100, exact in Decimal).
* ``effective_yield`` — ICE BofA index effective yield, percent (a yield, not a spread and not a return).
* ``yield`` — Moody's seasoned corporate bond yield average (bonds with 20+ years to maturity), percent.
* ``yield_spread`` — a nominal yield difference (Moody's Baa or Aaa minus the 10-year Treasury, computed by FRED),
  stored in basis points. It is not option-adjusted and the maturities do not match.
* ``total_return_index`` — ICE BofA total-return index level (index points).

Licensing (from the FRED series notes, verified 2026-12-18): ICE BofA data are "provided for your internal use only"
and may not be published or furnished to third parties; since April 2026 FRED serves only the latest 3 years of ICE
history. Moody's information "may not be copied or otherwise reproduced, repackaged, further transmitted ... or
stored for subsequent use for any such purpose". This lab stores the data locally for the user's internal research and
never commits it to the repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

OAS = "oas"
EFFECTIVE_YIELD = "effective_yield"
YIELD = "yield"
YIELD_SPREAD = "yield_spread"
TOTAL_RETURN_INDEX = "total_return_index"
METRICS = {
    OAS: "Option-adjusted spread (vs spot Treasury curve)",
    EFFECTIVE_YIELD: "Index effective yield",
    YIELD: "Corporate bond yield average",
    YIELD_SPREAD: "Nominal yield spread (not option-adjusted)",
    TOTAL_RETURN_INDEX: "Total-return index level",
}
CANONICAL_UNIT = {OAS: "bps", EFFECTIVE_YIELD: "percent", YIELD: "percent", YIELD_SPREAD: "bps",
                  TOTAL_RETURN_INDEX: "index"}
# Plausibility bounds in the SOURCE unit; a value outside them means the unit or the series is not what we expect.
SOURCE_BOUNDS = {OAS: (Decimal("-1"), Decimal("50")), EFFECTIVE_YIELD: (Decimal("-1"), Decimal("60")),
                 YIELD: (Decimal("0"), Decimal("30")), YIELD_SPREAD: (Decimal("-5"), Decimal("20")),
                 TOTAL_RETURN_INDEX: (Decimal("1"), Decimal("1000000"))}

ICE = "ICE Data Indices (ICE BofA)"
MOODYS = "Moody's"
FRED_DERIVED = "FRED (Moody's yield minus Treasury 10Y CMT)"
ICE_LICENSE = ("ICE BofA: internal use only; no publication or redistribution to third parties. FRED serves only "
               "the latest 3 years (since April 2026).")
MOODYS_LICENSE = "Moody's: no copying, redistribution or storage for redistribution; citation required."

INVESTMENT_GRADE = "investment_grade"
HIGH_YIELD = "high_yield"
GRADE_LABELS = {INVESTMENT_GRADE: "Investment grade", HIGH_YIELD: "High yield (speculative grade)"}
SEGMENT_LABELS = {"ig": "US Corporate (IG)", "aaa": "AAA", "aa": "AA", "a": "A", "bbb": "BBB",
                  "hy": "US High Yield", "bb": "BB", "b": "B", "ccc": "CCC and lower",
                  "moodys_aaa": "Moody's Aaa", "moodys_baa": "Moody's Baa"}


@dataclass(frozen=True)
class CreditSeries:
    series_id: str
    label: str
    metric: str
    segment: str
    grade: str
    provider: str
    frequency: str = "daily"
    source: str = "FRED"

    @property
    def source_unit(self) -> str:
        return "index" if self.metric == TOTAL_RETURN_INDEX else "percent"

    @property
    def canonical_unit(self) -> str:
        return CANONICAL_UNIT[self.metric]

    @property
    def to_canonical(self) -> Decimal:
        return Decimal(100) if self.canonical_unit == "bps" else Decimal(1)

    @property
    def source_url(self) -> str:
        return f"https://fred.stlouisfed.org/series/{self.series_id}"

    @property
    def licensing(self) -> str:
        return ICE_LICENSE if self.provider == ICE else MOODYS_LICENSE

    @property
    def licensed_ice(self) -> bool:
        return self.provider == ICE


def _ice(sid: str, label: str, metric: str, segment: str, grade: str) -> CreditSeries:
    return CreditSeries(sid, label, metric, segment, grade, ICE)


CREDIT_SERIES: tuple[CreditSeries, ...] = (
    _ice("BAMLC0A0CM", "ICE BofA US Corporate Index OAS", OAS, "ig", INVESTMENT_GRADE),
    _ice("BAMLC0A1CAAA", "ICE BofA AAA US Corporate Index OAS", OAS, "aaa", INVESTMENT_GRADE),
    _ice("BAMLC0A2CAA", "ICE BofA AA US Corporate Index OAS", OAS, "aa", INVESTMENT_GRADE),
    _ice("BAMLC0A3CA", "ICE BofA Single-A US Corporate Index OAS", OAS, "a", INVESTMENT_GRADE),
    _ice("BAMLC0A4CBBB", "ICE BofA BBB US Corporate Index OAS", OAS, "bbb", INVESTMENT_GRADE),
    _ice("BAMLH0A0HYM2", "ICE BofA US High Yield Index OAS", OAS, "hy", HIGH_YIELD),
    _ice("BAMLH0A1HYBB", "ICE BofA BB US High Yield Index OAS", OAS, "bb", HIGH_YIELD),
    _ice("BAMLH0A2HYB", "ICE BofA Single-B US High Yield Index OAS", OAS, "b", HIGH_YIELD),
    _ice("BAMLH0A3HYC", "ICE BofA CCC & Lower US High Yield Index OAS", OAS, "ccc", HIGH_YIELD),
    _ice("BAMLC0A0CMEY", "ICE BofA US Corporate Index effective yield", EFFECTIVE_YIELD, "ig", INVESTMENT_GRADE),
    _ice("BAMLC0A1CAAAEY", "ICE BofA AAA US Corporate Index effective yield", EFFECTIVE_YIELD, "aaa", INVESTMENT_GRADE),
    _ice("BAMLC0A4CBBBEY", "ICE BofA BBB US Corporate Index effective yield", EFFECTIVE_YIELD, "bbb", INVESTMENT_GRADE),
    _ice("BAMLH0A0HYM2EY", "ICE BofA US High Yield Index effective yield", EFFECTIVE_YIELD, "hy", HIGH_YIELD),
    _ice("BAMLH0A1HYBBEY", "ICE BofA BB US High Yield Index effective yield", EFFECTIVE_YIELD, "bb", HIGH_YIELD),
    _ice("BAMLH0A2HYBEY", "ICE BofA Single-B US High Yield Index effective yield", EFFECTIVE_YIELD, "b", HIGH_YIELD),
    _ice("BAMLH0A3HYCEY", "ICE BofA CCC & Lower US High Yield Index effective yield", EFFECTIVE_YIELD, "ccc",
         HIGH_YIELD),
    _ice("BAMLCC0A0CMTRIV", "ICE BofA US Corporate Index total return index", TOTAL_RETURN_INDEX, "ig",
         INVESTMENT_GRADE),
    _ice("BAMLHYH0A0HYM2TRIV", "ICE BofA US High Yield Index total return index", TOTAL_RETURN_INDEX, "hy",
         HIGH_YIELD),
    CreditSeries("DAAA", "Moody's seasoned Aaa corporate bond yield", YIELD, "moodys_aaa", INVESTMENT_GRADE, MOODYS),
    CreditSeries("DBAA", "Moody's seasoned Baa corporate bond yield", YIELD, "moodys_baa", INVESTMENT_GRADE, MOODYS),
    CreditSeries("AAA10Y", "Moody's Aaa yield minus 10-year Treasury", YIELD_SPREAD, "moodys_aaa", INVESTMENT_GRADE,
                 FRED_DERIVED),
    CreditSeries("BAA10Y", "Moody's Baa yield minus 10-year Treasury", YIELD_SPREAD, "moodys_baa", INVESTMENT_GRADE,
                 FRED_DERIVED),
)
BY_ID: dict[str, CreditSeries] = {s.series_id: s for s in CREDIT_SERIES}

# Spread differentials: (key, label, minuend, subtrahend). Same metric and unit on both sides, same date only.
DIFFERENTIALS: tuple[tuple[str, str, str, str], ...] = (
    ("hy_minus_ig_oas", "High yield minus investment grade OAS", "BAMLH0A0HYM2", "BAMLC0A0CM"),
    ("bbb_minus_aaa_oas", "BBB minus AAA OAS", "BAMLC0A4CBBB", "BAMLC0A1CAAA"),
    ("ccc_minus_bb_oas", "CCC & lower minus BB OAS", "BAMLH0A3HYC", "BAMLH0A1HYBB"),
    ("baa_minus_aaa_yield", "Moody's Baa minus Aaa yield (nominal)", "DBAA", "DAAA"),
)


def get(series_id: str) -> CreditSeries:
    try:
        return BY_ID[series_id]
    except KeyError:
        raise KeyError(f"unknown credit series {series_id!r}") from None
