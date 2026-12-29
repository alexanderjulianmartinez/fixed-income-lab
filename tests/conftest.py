"""Shared fixtures. All market data generated here is SYNTHETIC and lives only in temp test databases."""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fixed_income_lab.config import load_settings
from fixed_income_lab.market import freshness as fr
from fixed_income_lab.market.series import ALL_SERIES
from fixed_income_lab.storage import db

REPO = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
SYNTHETIC_REF = "synthetic://tests/conftest"
LAST_DAY = date(2026, 12, 15)  # a Tuesday
NOW = datetime(2026, 12, 16, 23, 0, tzinfo=UTC)  # 18:00 New York on Wed 2026-12-16
UNPUBLISHED = {"DGS2MO", "DGS4MO"}
# Fixed test inputs (not anyone's tax situation): the expected values in the tax and cash tests are derived from them,
# so tests stay independent of the editable example in config/tax_profile.toml.
TEST_TAX_PROFILE = """status = "illustrative_unconfirmed"
label = "Test fixture marginal rates"
federal_ordinary_rate = "35.00"
state_rate = "5.00"
local_rate = "2.00"
niit_rate = "3.8"
niit_applies = true
"""


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    (tmp_path / "config").mkdir()
    for name in ("settings.toml", "funds.toml"):  # committed defaults only; *.local.toml overrides never apply
        shutil.copy(REPO / "config" / name, tmp_path / "config" / name)
    (tmp_path / "config" / "tax_profile.toml").write_text(TEST_TAX_PROFILE)
    monkeypatch.setenv("FIL_ROOT", str(tmp_path))
    monkeypatch.delenv("FIL_DB_PATH", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    return tmp_path


@pytest.fixture
def settings(root):
    return load_settings(root)


@pytest.fixture
def conn(settings):
    c = db.connect(settings.database_path)
    db.init_db(c)
    yield c
    c.close()


def business_days(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if fr.is_business_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def synthetic_value(spec, i: int, n: int) -> Decimal:
    base = Decimal("4.00") + Decimal(spec.maturity_months) / Decimal(400)
    if spec.is_real:
        base -= Decimal("2.10")
    return (base + Decimal(i - n) * Decimal("0.01")).quantize(Decimal("0.01"))


@pytest.fixture
def seeded(conn):
    """60 synthetic business days for every published series; DGS2MO/DGS4MO marked unavailable."""
    days = business_days(LAST_DAY, 60)
    at = db.utcnow()
    for spec in ALL_SERIES:
        if spec.series_id in UNPUBLISHED:
            db.set_availability(conn, spec, "unavailable", "synthetic: not published", at)
            continue
        db.set_availability(conn, spec, "available", "synthetic", at)
        rows = [(d, synthetic_value(spec, i, len(days))) for i, d in enumerate(days)]
        db.upsert_observations(conn, spec, rows, SYNTHETIC_REF, at)
        db.record_run(conn, run_type="backfill", source=spec.source, series_id=spec.series_id, transport="test",
                      started_at=db.iso(at), finished_at=db.iso(at), status="success", rows_received=len(rows),
                      rows_inserted=len(rows), rows_revised=0, latest_observation_date=LAST_DAY.isoformat(),
                      request_reference=SYNTHETIC_REF, error=None)
    conn.commit()
    return conn
