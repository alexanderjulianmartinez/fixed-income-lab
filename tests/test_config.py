"""Configuration layering: committed generic defaults plus gitignored local overrides."""

from __future__ import annotations

from decimal import Decimal

from typer.testing import CliRunner

from fixed_income_lab.config import load_settings


def test_committed_defaults_are_generic(settings):
    assert settings.default_capital_usd == Decimal("10000")
    assert settings.web_host == "127.0.0.1"
    assert settings.schedule_label == "local.fixed-income-lab.daily"


def test_local_overrides_merge_key_by_key(root):
    (root / "config" / "settings.local.toml").write_text(
        '[cash_desk]\ndefault_capital_usd = "25000"\n[schedule]\nlabel = "example.label"\n')
    (root / "config" / "tax_profile.local.toml").write_text(
        'status = "user_confirmed"\nlabel = "mine"\nfederal_ordinary_rate = "22"\nstate_rate = "0"\n'
        'local_rate = "0"\nniit_rate = "3.8"\nniit_applies = false\n')
    s = load_settings(root)
    assert s.default_capital_usd == Decimal("25000") and s.schedule_label == "example.label"
    assert s.cash_benchmark_series[0] == "us_treasury_1m"  # untouched keys of a merged table survive
    assert s.schedule_hour == 19
    assert s.tax_profile.is_confirmed and s.tax_profile.federal_ordinary_rate == Decimal("22")


def test_no_automated_issuer_source_in_this_distribution(root):
    from fixed_income_lab.cli import app

    res = CliRunner().invoke(app, ["funds", "--help"])
    assert res.exit_code == 0 and "refresh" not in res.output and "observe" in res.output
