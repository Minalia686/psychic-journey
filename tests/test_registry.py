from __future__ import annotations

from pathlib import Path

from engine.registry import load_and_validate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
INSTRUMENTS = FIXTURES / "instruments.yaml"


def test_valid_fixtures_pass():
    result = load_and_validate(INSTRUMENTS, FIXTURES / "strategies", FIXTURES / "series.yaml")
    assert result.ok, result.errors
    assert set(result.registry.instruments) == {"SAF_PA", "RR_L", "HG_F", "EURUSD", "BTC_USDT"}
    assert "test-only" in result.registry.strategies


def test_missing_kill_variant_fails():
    result = load_and_validate(INSTRUMENTS, FIXTURES / "invalid" / "missing_kill")
    assert not result.ok
    assert any("KILL" in e for e in result.errors), result.errors


def test_unknown_instrument_variant_fails():
    result = load_and_validate(INSTRUMENTS, FIXTURES / "invalid" / "unknown_instrument")
    assert not result.ok
    assert any("NOPE_XX" in e for e in result.errors), result.errors


def test_bad_dsl_variant_fails():
    result = load_and_validate(INSTRUMENTS, FIXTURES / "invalid" / "bad_dsl")
    assert not result.ok
    assert any("kill1" in e for e in result.errors), result.errors
