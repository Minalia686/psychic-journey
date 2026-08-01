from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from engine.config import EngineConfig, load_config
from engine.evaluate import evaluate_all, load_registry_for_evaluate
from engine.ingest import ingest_all, load_registry_for_ingest
from engine.models import Resolution
from engine.process import process_all

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
FIXTURE_BARS = FIXTURES / "bars"


def _config(tmp_path: Path) -> EngineConfig:
    base = load_config(ROOT / "engine.yaml")
    return EngineConfig(
        data_dir=tmp_path / "data",
        raw_bars_dir=tmp_path / "data" / "raw_bars",
        bars_dir=tmp_path / "data" / "bars",
        db_path=tmp_path / "data" / "engine.db",
        instruments_path=FIXTURES / "instruments.yaml",
        strategies_dir=FIXTURES / "strategies",
        series_path=FIXTURES / "series.yaml",
        series_dir=tmp_path / "data" / "series",
        rate_limit_rpm=1000,
        calendars=base.calendars,
        daily_grace_hours=base.daily_grace_hours,
        intraday_grace_multiple=base.intraday_grace_multiple,
        contracts_dir=FIXTURE_BARS / "contracts",
        continuous=base.continuous,
    )


def test_hourly_ccxt_ingest_process_evaluate(tmp_path):
    config = _config(tmp_path)
    registry = load_registry_for_ingest(config)

    ingest_results = ingest_all(registry, config, fixture_root=FIXTURE_BARS)
    btc_h1 = [r for r in ingest_results if r.instrument_id == "BTC_USDT"]
    assert btc_h1
    assert all(r.ok for r in btc_h1)
    assert any(r.resolution == Resolution.H1 and r.rows_stored > 0 for r in btc_h1)

    process_results = process_all(registry, config)
    btc_processed = [r for r in process_results if r.instrument_id == "BTC_USDT"]
    assert btc_processed
    assert all(r.ok for r in btc_processed)

    eval_registry = load_registry_for_evaluate(config)
    now = datetime(2024, 1, 8, 5, 0, tzinfo=UTC)
    result = evaluate_all(eval_registry, config, now=now, dry_run=True)
    fired = [o for o in result.outcomes if o.fired]
    assert any(o.condition_id == "btc_entry" for o in fired)


def test_continuous_hg_f_process(tmp_path):
    config = _config(tmp_path)
    registry = load_registry_for_ingest(config)
    results = process_all(registry, config)
    hg = next(r for r in results if r.instrument_id == "HG_F")
    assert hg.ok
    assert hg.rows_out == 7
