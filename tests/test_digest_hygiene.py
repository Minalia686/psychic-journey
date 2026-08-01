from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from engine.config import EngineConfig
from engine.digest import build_digest
from engine.hygiene import run_hygiene
from engine.registry import load_and_validate
from engine.store import db as dbmod
from tests.test_catalysts import CaptureSender

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def _config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        data_dir=tmp_path / "data",
        raw_bars_dir=tmp_path / "data" / "raw_bars",
        bars_dir=tmp_path / "data" / "bars",
        db_path=tmp_path / "data" / "engine.db",
        instruments_path=FIXTURES / "instruments.yaml",
        strategies_dir=FIXTURES / "strategies",
        rate_limit_rpm=1000,
    )


def test_build_digest_includes_strategy(tmp_path):
    config = _config(tmp_path)
    result = load_and_validate(
        config.instruments_path,
        config.strategies_dir,
        FIXTURES / "series.yaml",
    )
    assert result.ok
    text = build_digest(result.registry, config, now=datetime(2026, 8, 1, tzinfo=UTC))
    assert "test-only" in text
    assert "next catalyst" in text
    assert "Safran H1 results" in text


def test_hygiene_nudges_stale_thesis(tmp_path):
    config = _config(tmp_path)
    result = load_and_validate(
        config.instruments_path,
        config.strategies_dir,
        FIXTURES / "series.yaml",
    )
    assert result.ok
    conn = dbmod.init_db(config.db_path)
    sender = CaptureSender()
    hygiene_result = run_hygiene(
        conn,
        result.registry,
        config,
        sender,
        now=datetime(2026, 8, 1, tzinfo=UTC),
    )
    assert hygiene_result.nudges_sent >= 1
    assert any("[HYGIENE]" in m and "test-only" in m for m in sender.messages)
