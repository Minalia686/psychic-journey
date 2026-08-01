from __future__ import annotations

from datetime import UTC, datetime

from engine.conditions.context import EvaluationContext
from engine.models import ConditionKind, ConditionSpec, StrategyManifest, StrategyState
from engine.notify.format import format_trade_alert
from tests.condition_helpers import equity, make_bars


def _strategy() -> StrategyManifest:
    return StrategyManifest(
        id="saf-staged-entry",
        instruments=["SAF_PA"],
        state=StrategyState.WATCHING,
        thesis="test",
        premises=[],
        conditions=[
            ConditionSpec(
                id="entry_t1",
                kind=ConditionKind.BUY,
                when="close('SAF_PA') <= 306",
                action="BUY tranche 1 = X% of target",
            ),
            ConditionSpec(
                id="kill",
                kind=ConditionKind.KILL,
                when="close('SAF_PA') > 999999",
                action="Exit",
            ),
        ],
    )


def test_trade_alert_template():
    strategy = _strategy()
    condition = strategy.conditions[0]
    instruments = {"SAF_PA": equity("SAF_PA")}
    bars = {"SAF_PA": make_bars("SAF_PA", [305.4], start="2026-08-14")}
    ctx = EvaluationContext(instruments, bars)
    bar_ts = datetime(2026, 8, 14, tzinfo=UTC)

    text = format_trade_alert(
        alert_id=8123,
        strategy=strategy,
        condition=condition,
        ctx=ctx,
        bar_ts=bar_ts,
        rule_line="close 305.40 ≤ 306",
    )

    assert text.startswith("[BUY] SAF_PA — entry_t1")
    assert "close 305.40 ≤ 306" in text
    assert "(bar 2026-08-14, data fresh)" in text
    assert "Action on file: BUY tranche 1 = X% of target" in text
    assert "strategy: saf-staged-entry" in text
    assert "/ack 8123" in text
    assert "/override 8123 <reason>" in text
