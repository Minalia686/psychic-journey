from __future__ import annotations

from pathlib import Path

from engine.config import EngineConfig
from engine.simulate import parse_price_spec, simulate_strategy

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
        series_path=FIXTURES / "series.yaml",
        rate_limit_rpm=1000,
    )


def test_simulate_produces_formatted_alert(tmp_path, capsys):
    config = _config(tmp_path)
    prices = parse_price_spec("SAF_PA=305")
    result = simulate_strategy("test-only", prices, config, dry_run=True)

    assert "entry_t1" in result.triggered
    assert result.messages
    msg = result.messages[0]
    assert msg.startswith("[BUY] SAF_PA — entry_t1")
    assert "close 305.00 ≤ 306" in msg
    assert "Action on file: BUY tranche 1 = X% of target" in msg
    assert "strategy: test-only" in msg
    assert "/ack 0" in msg

    captured = capsys.readouterr()
    assert "[BUY] SAF_PA — entry_t1" in captured.out
