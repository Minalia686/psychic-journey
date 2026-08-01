"""Load runtime configuration from engine.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class EngineConfig:
    data_dir: Path
    bars_dir: Path
    db_path: Path
    instruments_path: Path
    strategies_dir: Path
    rate_limit_rpm: int
    overlap_bars: int = 5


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

    data_dir = Path(paths.get("data_dir", "data"))
    return EngineConfig(
        data_dir=data_dir,
        bars_dir=Path(paths.get("bars_dir", data_dir / "bars")),
        db_path=Path(paths.get("db_path", data_dir / "engine.db")),
        instruments_path=Path(paths.get("instruments", "instruments.yaml")),
        strategies_dir=Path(paths.get("strategies_dir", "strategies")),
        rate_limit_rpm=int(rate_limits.get("default_requests_per_minute", 30)),
    )
