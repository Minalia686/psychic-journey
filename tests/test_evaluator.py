from __future__ import annotations

import pytest

from engine.conditions.context import EvaluationContext
from engine.conditions.evaluator import evaluate_expression
from engine.models import AssetClass, Instrument, SourceMapping
from tests.condition_helpers import equity, make_bars


def _registry() -> dict[str, Instrument]:
    items = [
        equity("SAF_PA", "EUR", "XPAR"),
        equity("HG_F", "USD", "CME"),
        Instrument(
            id="EURUSD",
            name="EURUSD",
            asset_class=AssetClass.FX,
            currency="USD",
            calendar="24x5",
            sources=[SourceMapping(source="yfinance", symbol="EURUSD=X", priority=0)],
        ),
    ]
    return {i.id: i for i in items}


def test_close_comparison():
    bars = {"SAF_PA": make_bars("SAF_PA", [310.0, 305.0, 300.0])}
    ctx = EvaluationContext(_registry(), bars)
    assert evaluate_expression("close('SAF_PA') <= 306", ctx) is True


def test_sma_ratio():
    closes = [float(i) for i in range(1, 205)]
    bars = {"HG_F": make_bars("HG_F", closes)}
    ctx = EvaluationContext(_registry(), bars)
    result = evaluate_expression("close('HG_F') / sma('HG_F', 200) < 0.9", ctx)
    assert result is False


def test_in_ccy_with_fx_pair():
    bars = {
        "SAF_PA": make_bars("SAF_PA", [300.0]),
        "EURUSD": make_bars("EURUSD", [1.10]),
    }
    ctx = EvaluationContext(_registry(), bars)
    value = evaluate_expression("in_ccy('SAF_PA', 'USD')", ctx)
    assert value == pytest.approx(330.0)


def test_cross_below():
    bars = {"SAF_PA": make_bars("SAF_PA", [310.0, 305.0])}
    ctx = EvaluationContext(_registry(), bars)
    assert evaluate_expression("cross_below('SAF_PA', 306)", ctx) is True


def test_nan_comparison_is_false():
    bars = {"SAF_PA": make_bars("SAF_PA", [300.0])}
    ctx = EvaluationContext(_registry(), bars)
    assert evaluate_expression("sma('SAF_PA', 20) < 1", ctx) is False
