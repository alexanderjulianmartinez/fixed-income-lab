"""The SYNTHETIC demo database: built separately, clearly marked, never mixed with real data."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from fixed_income_lab import demo
from fixed_income_lab.config import load_settings
from fixed_income_lab.research import funds as fd
from fixed_income_lab.storage import db

END = date(2026, 12, 15)


@pytest.fixture
def demo_db(root, monkeypatch):
    s = load_settings(root)
    path = root / "data" / "demo.sqlite"
    counts = demo.build(path, fd.load_universe(root, s.funds.universe_path), END)
    assert counts["observations"] > 100_000 and counts["credit_observations"] > 0 and counts["cash_observations"] == 4
    monkeypatch.setenv("FIL_DB_PATH", str(path))
    return path


def test_demo_is_marked_and_only_synthetic(demo_db):
    conn = db.connect(demo_db)
    assert demo.is_demo(conn)
    refs = {r[0] for r in conn.execute("SELECT DISTINCT source_reference FROM observations")}
    assert refs == {demo.REF}
    assert {r[0] for r in conn.execute("SELECT DISTINCT source_reference FROM credit_observations")} == {demo.REF}
    names = [r[0] for r in conn.execute("SELECT value FROM fund_observations WHERE field='name'")]
    assert names and all("synthetic" in n for n in names)
    conn.close()


def test_demo_refuses_to_overwrite_a_research_database(root):
    real = root / "data" / "real.sqlite"
    c = db.connect(real)
    db.init_db(c)
    c.close()
    with pytest.raises(demo.DemoDatabaseError):
        demo.build(real, fd.load_universe(root, "config/funds.toml"), END)
    assert not demo.is_demo_path(real)


def test_commands_that_fetch_or_export_refuse_the_demo_database(demo_db):
    from fixed_income_lab.cli import app

    runner = CliRunner()
    for args in (["refresh"], ["backfill"], ["export"], ["report"], ["daily"], ["credit", "refresh"]):
        res = runner.invoke(app, args)
        assert res.exit_code == 2 and "synthetic demo database" in res.output, args


def test_web_shows_the_demo_banner(demo_db):
    from fixed_income_lab.web.app import app

    c = TestClient(app)
    for page in ("/", "/cash", "/funds", "/credit", "/credit/cycles?period=gfc", "/ladders"):
        r = c.get(page)
        assert r.status_code == 200 and "Synthetic demonstration data" in r.text, page
