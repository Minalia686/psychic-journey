"""Load runtime configuration from engine.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ContinuousConfig:
    contracts: tuple[str, ...]
    roll_rule: str = "volume_switch"
    adjust_method: str = "ratio"


@dataclass(frozen=True)
class CalendarConfig:
    timezone: str
    weekmask: str
    session_close: str | None
    holidays: tuple[str, ...] = ()


@dataclass(frozen=True)
class EngineConfig:
    data_dir: Path
    raw_bars_dir: Path
    bars_dir: Path
    db_path: Path
    instruments_path: Path
    strategies_dir: Path
    rate_limit_rpm: int
    overlap_bars: int = 5
    calendars: dict[str, CalendarConfig] = field(default_factory=dict)
    daily_grace_hours: float = 18.0
    intraday_grace_multiple: float = 2.0
    contracts_dir: Path | None = None
    continuous: dict[str, ContinuousConfig] = field(default_factory=dict)
    series_dir: Path | None = None
    series_path: Path | None = None


def _parse_calendar(raw: dict) -> CalendarConfig:
    return CalendarConfig(
        timezone=str(raw.get("timezone", "UTC")),
        weekmask=str(raw.get("weekmask", "Mon Tue Wed Thu Fri")),
        session_close=raw.get("session_close"),
        holidays=tuple(raw.get("holidays") or ()),
    )


def load_config(config_path: Path | None = None) -> EngineConfig:
    """Load engine.yaml, applying defaults for any missing keys."""
    path = config_path or Path("engine.yaml")
    data: dict = {}
    if path.exists():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            data = loaded

    paths = data.get("paths", {}) if isinstance(data.get("paths"), dict) else {}
    rate_limits = data.get("rate_limits", {}) if isinstance(data.get("rate_limits"), dict) else {}
    freshness = data.get("freshness", {}) if isinstance(data.get("freshness"), dict) else {}
    calendars_raw = data.get("calendars", {}) if isinstance(data.get("calendars"), dict) else {}
    continuous_raw = data.get("continuous", {}) if isinstance(data.get("continuous"), dict) else {}

    data_dir = Path(paths.get("data_dir", "data"))
    calendars = {
        key: _parse_calendar(val) for key, val in calendars_raw.items() if isinstance(val, dict)
    }
    continuous = _parse_continuous(continuous_raw)

    return EngineConfig(
        data_dir=data_dir,
        raw_bars_dir=Path(paths.get("raw_bars_dir", data_dir / "raw_bars")),
        bars_dir=Path(paths.get("bars_dir", data_dir / "bars")),
        db_path=Path(paths.get("db_path", data_dir / "engine.db")),
        instruments_path=Path(paths.get("instruments", "instruments.yaml")),
        strategies_dir=Path(paths.get("strategies_dir", "strategies")),
        rate_limit_rpm=int(rate_limits.get("default_requests_per_minute", 30)),
        calendars=calendars,
        daily_grace_hours=float(freshness.get("daily_grace_hours", 18)),
        intraday_grace_multiple=float(freshness.get("intraday_grace_multiple", 2)),
        contracts_dir=Path(paths.get("contracts_dir", data_dir / "raw_bars" / "contracts")),
        continuous=continuous,
        series_dir=Path(paths.get("series_dir", data_dir / "series")),
        series_path=Path(paths.get("series", "series.yaml")),
    )


def _parse_continuous(raw: dict) -> dict[str, ContinuousConfig]:
    out: dict[str, ContinuousConfig] = {}
    for instrument_id, cfg in raw.items():
        if not isinstance(cfg, dict):
            continue
        contracts = cfg.get("contracts") or []
        if not isinstance(contracts, list) or not contracts:
            continue
        out[str(instrument_id)] = ContinuousConfig(
            contracts=tuple(str(c) for c in contracts),
            roll_rule=str(cfg.get("roll_rule", "volume_switch")),
            adjust_method=str(cfg.get("adjust_method", "ratio")),
        )
    return out
