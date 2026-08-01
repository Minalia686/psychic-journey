from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.config import CalendarConfig, EngineConfig
from engine.ingest import ingest_all, load_registry_for_ingest
from engine.models import Resolution
from engine.process import process_all
from engine.store import bars as barsmod

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
FIXTURE_ROOT = FIXTURES / "bars"


def _test_config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        data_dir=tmp_path / "data",
        raw_bars_dir=tmp_path / "data" / "raw_bars",
        bars_dir=tmp_path / "data" / "bars",
        db_path=tmp_path / "data" / "engine.db",
        instruments_path=FIXTURES / "instruments.yaml",
        strategies_dir=FIXTURES / "strategies",
        rate_limit_rpm=1000,
        calendars={
            "XPAR": CalendarConfig(
                timezone="Europe/Paris",
                weekmask="Mon Tue Wed Thu Fri",
                session_close="17:30",
            ),
            "XLON": CalendarConfig(
                timezone="Europe/London",
                weekmask="Mon Tue Wed Thu Fri",
                session_close="16:30",
            ),
            "CME": CalendarConfig(
                timezone="America/Chicago",
                weekmask="Mon Tue Wed Thu Fri",
                session_close="17:00",
            ),
            "24x5": CalendarConfig(
                timezone="UTC",
                weekmask="Mon Tue Wed Thu Fri",
                session_close=None,
            ),
        },
    )


def test_ingest_then_process_pipeline(tmp_path: Path):
    config = _test_config(tmp_path)
    registry = load_registry_for_ingest(config)
    ingest_results = ingest_all(registry, config, fixture_root=FIXTURE_ROOT)
    assert all(r.ok for r in ingest_results)

    process_results = process_all(
        registry,
        config,
        now=datetime(2024, 1, 9, tzinfo=UTC),
    )
    assert all(r.ok for r in process_results)

    rr_raw = barsmod.read_bars(barsmod.parquet_path(config.raw_bars_dir, "RR_L", Resolution.D1))
    rr_canon = barsmod.read_bars(barsmod.parquet_path(config.bars_dir, "RR_L", Resolution.D1))
    assert rr_raw["close"].iloc[0] == 288.0
    assert rr_canon["close"].iloc[0] == pytest.approx(2.88)

    second = process_all(registry, config, now=datetime(2024, 1, 9, tzinfo=UTC))
    assert all(r.ok for r in second)
    rr_canon_2 = barsmod.read_bars(barsmod.parquet_path(config.bars_dir, "RR_L", Resolution.D1))
    assert rr_canon.equals(rr_canon_2)
