"""Settings and tax profile loading.

Settings live in `config/settings.toml` and `config/tax_profile.toml` at the repository root. Both files are generic,
committed defaults. Local, gitignored overrides keep personal values out of the repository:

- `config/settings.local.toml` is merged over `settings.toml` (tables merge key by key; other values replace);
- `config/tax_profile.local.toml`, when present, is used instead of `tax_profile.toml`.

Environment overrides: FIL_ROOT (repository root), FIL_DB_PATH, FRED_API_KEY, FIL_WEB_PORT.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from fixed_income_lab.decimals import D


def repo_root() -> Path:
    env = os.environ.get("FIL_ROOT")
    if env:
        return Path(env).resolve()
    # src/fixed_income_lab/config.py -> repo root
    return Path(__file__).resolve().parents[2]


def _load_dotenv(root: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines); never overrides the real environment."""
    path = root / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _read_toml(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def load_raw_settings(root: Path) -> dict:
    """settings.toml merged with the optional, gitignored settings.local.toml."""
    raw = _read_toml(root / "config" / "settings.toml")
    local = root / "config" / "settings.local.toml"
    return _merge(raw, _read_toml(local)) if local.exists() else raw


def tax_profile_path(root: Path) -> Path:
    local = root / "config" / "tax_profile.local.toml"
    return local if local.exists() else root / "config" / "tax_profile.toml"


@dataclass(frozen=True)
class TaxProfile:
    status: str
    label: str
    federal_ordinary_rate: Decimal  # percent
    state_rate: Decimal
    local_rate: Decimal
    niit_rate: Decimal
    niit_applies: bool = True

    @property
    def is_confirmed(self) -> bool:
        return self.status == "user_confirmed"

    @classmethod
    def from_dict(cls, data: dict) -> TaxProfile:
        return cls(
            status=str(data.get("status", "illustrative_unconfirmed")),
            label=str(data.get("label", "")),
            federal_ordinary_rate=D(data["federal_ordinary_rate"]),
            state_rate=D(data["state_rate"]),
            local_rate=D(data["local_rate"]),
            niit_rate=D(data["niit_rate"]),
            niit_applies=bool(data.get("niit_applies", True)),
        )

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "label": self.label,
            "unit": "percent",
            "federal_ordinary_rate": str(self.federal_ordinary_rate),
            "state_rate": str(self.state_rate),
            "local_rate": str(self.local_rate),
            "niit_rate": str(self.niit_rate),
            "niit_applies": self.niit_applies,
        }


@dataclass(frozen=True)
class CapitalMaturitySettings:
    enabled: bool = True
    horizon_months: int = 12
    cash_allocation_usd: Decimal = Decimal(0)
    ladder_terms: tuple[str, ...] = ("1m", "2m", "3m", "4m", "6m", "12m")
    single_term: str = "3m"
    custom_allocation_usd: tuple[tuple[str, Decimal], ...] = ()
    rolling: bool = True
    reinvestment: str = "gross_reinvested"
    cash_follows_scenario: bool = True
    checkpoint_months: tuple[int, ...] = (1, 3, 6, 12)
    fallback_cash_apy: Decimal | None = None

    @classmethod
    def from_dict(cls, d: dict) -> CapitalMaturitySettings:
        fb = str(d.get("fallback_cash_apy", "")).strip()
        return cls(
            enabled=bool(d.get("enabled", True)),
            horizon_months=int(d.get("horizon_months", 12)),
            cash_allocation_usd=D(str(d.get("cash_allocation_usd", "0"))),
            ladder_terms=tuple(d.get("ladder_terms", cls.ladder_terms)),
            single_term=str(d.get("single_term", "3m")),
            custom_allocation_usd=tuple((k, D(str(v))) for k, v in d.get("custom_allocation_usd", {}).items()),
            rolling=bool(d.get("rolling", True)),
            reinvestment=str(d.get("reinvestment", "gross_reinvested")),
            cash_follows_scenario=bool(d.get("cash_follows_scenario", True)),
            checkpoint_months=tuple(int(x) for x in d.get("checkpoint_months", (1, 3, 6, 12))),
            fallback_cash_apy=D(fb) if fb else None,
        )


@dataclass(frozen=True)
class FundSettings:
    """v0.4 fixed-income fund research ([funds] in settings.toml)."""

    enabled: bool = True
    universe_path: str = "config/funds.toml"
    characteristics_stale_after_days: int = 7
    price_stale_after_business_days: int = 3
    yield_change_bps: Decimal = Decimal("25")
    duration_change_years: Decimal = Decimal("0.5")
    drawdown_alert_pct: Decimal = Decimal("5")
    yield_pairs: tuple[tuple[str, str], ...] = (("LQD", "IEF"), ("HYG", "SHY"), ("JNK", "SHY"))
    scenario_shifts_bps: tuple[int, ...] = (-200, -100, -50, 50, 100, 200)

    @classmethod
    def from_dict(cls, d: dict) -> FundSettings:
        base = cls()
        return cls(
            enabled=bool(d.get("enabled", base.enabled)),
            universe_path=str(d.get("universe_path", base.universe_path)),
            characteristics_stale_after_days=int(d.get("characteristics_stale_after_days",
                                                       base.characteristics_stale_after_days)),
            price_stale_after_business_days=int(d.get("price_stale_after_business_days",
                                                      base.price_stale_after_business_days)),
            yield_change_bps=D(str(d.get("yield_change_bps", base.yield_change_bps))),
            duration_change_years=D(str(d.get("duration_change_years", base.duration_change_years))),
            drawdown_alert_pct=D(str(d.get("drawdown_alert_pct", base.drawdown_alert_pct))),
            yield_pairs=tuple((str(a), str(b)) for a, b in d.get("yield_pairs", base.yield_pairs)),
            scenario_shifts_bps=tuple(int(x) for x in d.get("scenario_shifts_bps", base.scenario_shifts_bps)),
        )


@dataclass(frozen=True)
class CreditSettings:
    """v0.5 credit market intelligence ([credit] in settings.toml)."""

    enabled: bool = True
    refresh_in_daily: bool = True
    request_pause_seconds: float = 2.0
    stale_after_business_days: int = 3
    short_sample_years: Decimal = Decimal("10")
    change_lag_obs: int = 21
    ig_oas_change_bps: Decimal = Decimal("15")
    hy_oas_change_bps: Decimal = Decimal("50")
    bbb_aaa_change_bps: Decimal = Decimal("10")
    ccc_bb_change_bps: Decimal = Decimal("75")
    percentile_high: Decimal = Decimal("90")
    percentile_low: Decimal = Decimal("10")
    divergence_bps: Decimal = Decimal("20")
    fund_drawdown_pct: Decimal = Decimal("5")
    premium_default_probability_pct: Decimal = Decimal("2")
    premium_recovery_pct: Decimal = Decimal("40")
    periods: tuple[dict, ...] = ()
    scenarios: tuple[dict, ...] = ()
    scenario_funds: tuple[str, ...] = ("SHY", "IEF", "TLT", "AGG", "LQD", "HYG", "JNK")

    @classmethod
    def from_dict(cls, d: dict) -> CreditSettings:
        base = cls()

        def dec(k: str) -> Decimal:
            return D(str(d.get(k, getattr(base, k))))

        return cls(
            enabled=bool(d.get("enabled", base.enabled)),
            refresh_in_daily=bool(d.get("refresh_in_daily", base.refresh_in_daily)),
            request_pause_seconds=float(d.get("request_pause_seconds", base.request_pause_seconds)),
            stale_after_business_days=int(d.get("stale_after_business_days", base.stale_after_business_days)),
            short_sample_years=dec("short_sample_years"), change_lag_obs=int(d.get("change_lag_obs", 21)),
            ig_oas_change_bps=dec("ig_oas_change_bps"), hy_oas_change_bps=dec("hy_oas_change_bps"),
            bbb_aaa_change_bps=dec("bbb_aaa_change_bps"), ccc_bb_change_bps=dec("ccc_bb_change_bps"),
            percentile_high=dec("percentile_high"), percentile_low=dec("percentile_low"),
            divergence_bps=dec("divergence_bps"), fund_drawdown_pct=dec("fund_drawdown_pct"),
            premium_default_probability_pct=dec("premium_default_probability_pct"),
            premium_recovery_pct=dec("premium_recovery_pct"),
            periods=tuple(dict(x) for x in d.get("periods", ())),
            scenarios=tuple(dict(x) for x in d.get("scenarios", ())),
            scenario_funds=tuple(str(x) for x in d.get("scenario_funds", base.scenario_funds)),
        )


@dataclass(frozen=True)
class Settings:
    root: Path
    database_path: Path
    reports_dir: Path
    exports_dir: Path
    backfill_start: date | None
    refresh_lookback_days: int
    request_pause_seconds: float
    timeout_seconds: float
    market_stale_after_business_days: int
    cash_stale_after_days: int
    timezone: str
    treasury_after_tax_advantage_bps: Decimal
    curve_spread_change_5obs_bps: Decimal
    real_10y_change_1m_bps: Decimal
    default_capital_usd: Decimal
    cash_benchmark_series: tuple[str, ...]
    primary_benchmark_series: str
    web_host: str
    web_port: int
    schedule_hour: int
    schedule_minute: int
    schedule_timezone: str
    schedule_label: str
    tax_profile: TaxProfile
    capital_maturity: CapitalMaturitySettings = field(default_factory=CapitalMaturitySettings)
    funds: FundSettings = field(default_factory=FundSettings)
    credit: CreditSettings = field(default_factory=CreditSettings)
    fred_api_key: str | None = field(default=None, repr=False)


def load_settings(root: Path | None = None) -> Settings:
    root = root or repo_root()
    _load_dotenv(root)
    raw = load_raw_settings(root)
    tax = TaxProfile.from_dict(_read_toml(tax_profile_path(root)))

    def path(p: str) -> Path:
        candidate = Path(p)
        return candidate if candidate.is_absolute() else root / candidate

    st, ing, fr, th, cd, web, sch = (
        raw["storage"],
        raw["ingestion"],
        raw["freshness"],
        raw["thresholds"],
        raw["cash_desk"],
        raw["web"],
        raw["schedule"],
    )
    start = ing.get("backfill_start") or None
    return Settings(
        root=root,
        database_path=path(os.environ.get("FIL_DB_PATH") or st["database_path"]),
        reports_dir=path(st["reports_dir"]),
        exports_dir=path(st["exports_dir"]),
        backfill_start=date.fromisoformat(start) if start else None,
        refresh_lookback_days=int(ing["refresh_lookback_days"]),
        request_pause_seconds=float(ing["request_pause_seconds"]),
        timeout_seconds=float(ing["timeout_seconds"]),
        market_stale_after_business_days=int(fr["market_stale_after_business_days"]),
        cash_stale_after_days=int(fr["cash_stale_after_days"]),
        timezone=str(fr["timezone"]),
        treasury_after_tax_advantage_bps=D(th["treasury_after_tax_advantage_bps"]),
        curve_spread_change_5obs_bps=D(th["curve_spread_change_5obs_bps"]),
        real_10y_change_1m_bps=D(th["real_10y_change_1m_bps"]),
        default_capital_usd=D(cd["default_capital_usd"]),
        cash_benchmark_series=tuple(cd["benchmark_series"]),
        primary_benchmark_series=str(cd["primary_benchmark_series"]),
        web_host=str(web["host"]),
        web_port=int(os.environ.get("FIL_WEB_PORT") or web["port"]),
        schedule_hour=int(sch["hour"]),
        schedule_minute=int(sch["minute"]),
        schedule_timezone=str(sch["timezone"]),
        schedule_label=str(sch.get("label") or "local.fixed-income-lab.daily"),
        tax_profile=tax,
        capital_maturity=CapitalMaturitySettings.from_dict(raw.get("capital_maturity", {})),
        funds=FundSettings.from_dict(raw.get("funds", {})),
        credit=CreditSettings.from_dict(raw.get("credit", {})),
        fred_api_key=os.environ.get("FRED_API_KEY") or None,
    )
