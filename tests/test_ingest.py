from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.config import EngineConfig
from engine.ingest import (
    backfill_instrument,
    ingest_all,
    ingest_instrument,
    load_registry_for_ingest,
)
from engine.models import AssetClass, Instrument, Resolution, SourceMapping
from engine.store import bars as barsmod
from engine.store import db as dbmod

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
FIXTURE_ROOT = FIXTURES / "bars"


@pytest.fixture
def engine_config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        data_dir=tmp_path / "data",
        raw_bars_dir=tmp_path / "data" / "raw_bars",
        bars_dir=tmp_path / "data" / "bars",
        db_path=tmp_path / "data" / "engine.db",
        instruments_path=FIXTURES / "instruments.yaml",
        strategies_dir=FIXTURES / "strategies",
        rate_limit_rpm=1000,
    )


def test_incremental_ingest_is_byte_identical(engine_config: EngineConfig):
    registry = load_registry_for_ingest(engine_config)
    first = ingest_all(registry, engine_config, fixture_root=FIXTURE_ROOT)
    assert all(r.ok for r in first)

    paths = [
        barsmod.parquet_path(engine_config.raw_bars_dir, inst_id, Resolution.D1)
        for inst_id, inst in registry.instruments.items()
        if not all(m.source.startswith("ccxt:") for m in inst.sources)
    ]
    first_bytes = {p: p.read_bytes() for p in paths}

    second = ingest_all(registry, engine_config, fixture_root=FIXTURE_ROOT)
    assert all(r.ok for r in second)
    for path, content in first_bytes.items():
        assert path.read_bytes() == content


def test_source_fallback_uses_stooq(tmp_path: Path, engine_config: EngineConfig):
    inst = Instrument(
        id="SAF_PA_FB",
        name="Safran fallback test",
        asset_class=AssetClass.EQUITY,
        currency="EUR",
        calendar="XPAR",
        sources=[
            SourceMapping(source="yfinance", symbol="MISSING.SYM", priority=0),
            SourceMapping(source="stooq", symbol="SAF.PA", priority=1),
        ],
    )
    conn = dbmod.init_db(engine_config.db_path)
    try:
        result = ingest_instrument(
            conn,
            inst,
            raw_bars_dir=engine_config.raw_bars_dir,
            fixture_root=FIXTURE_ROOT,
            rate_limit_rpm=1000,
        )
    finally:
        conn.close()

    assert result.ok
    assert result.source == "stooq"
    path = barsmod.parquet_path(engine_config.raw_bars_dir, inst.id, Resolution.D1)
    stored = barsmod.read_bars(path)
    assert len(stored) == 5


def test_backfill_cli_path(engine_config: EngineConfig):
    registry = load_registry_for_ingest(engine_config)
    inst = registry.instruments["HG_F"]
    result = backfill_instrument(
        inst,
        engine_config,
        start=datetime(2024, 1, 1, tzinfo=UTC),
        fixture_root=FIXTURE_ROOT,
    )
    assert result.ok
    assert result.rows_fetched == 5

    path = barsmod.parquet_path(engine_config.raw_bars_dir, "HG_F", Resolution.D1)
    stored = barsmod.read_bars(path)
    assert stored["source"].iloc[0] == "yfinance"


def test_ingest_updates_ingest_state(engine_config: EngineConfig):
    registry = load_registry_for_ingest(engine_config)
    ingest_all(registry, engine_config, fixture_root=FIXTURE_ROOT)

    conn = dbmod.init_db(engine_config.db_path)
    try:
        last_ts = dbmod.get_ingest_last_ts(conn, "SAF_PA", "1d", "yfinance")
        assert last_ts is not None
        assert "2024-01-08" in last_ts
    finally:
        conn.close()
