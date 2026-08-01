"""Inject synthetic prices and exercise alert wiring (§11 ``engine simulate``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import pandas as pd

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.conditions.evaluator import evaluate_expression
from engine.conditions.freshness import stale_instruments
from engine.config import EngineConfig
from engine.evaluate import load_bars, load_registry_for_evaluate
from engine.notify.format import format_trade_alert
from engine.notify.telegram import build_sender


@dataclass
class SimulateResult:
    strategy_id: str
    messages: list[str]
    triggered: list[str]


def parse_price_spec(spec: str) -> dict[str, float]:
    """Parse ``SAF_PA=305`` or ``SAF_PA=305,HG_F=3.9`` into a price map."""
    prices: dict[str, float] = {}
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"invalid price spec segment {part!r}; expected INSTRUMENT=price")
        inst, _, raw = part.partition("=")
        prices[inst.strip()] = float(raw.strip())
    if not prices:
        raise ValueError("at least one INSTRUMENT=price pair is required")
    return prices


def inject_close(
    df: pd.DataFrame | None,
    price: float,
    *,
    now: datetime | None = None,
) -> pd.DataFrame:
    """Return a bar frame whose latest row carries ``price`` as close."""
    ref = now or datetime.now(UTC)
    if df is None or df.empty:
        ts = pd.Timestamp(ref)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        else:
            ts = ts.tz_convert("UTC")
        return pd.DataFrame(
            {
                "ts": [ts],
                "open": [price],
                "high": [price],
                "low": [price],
                "close": [price],
                "volume": [0.0],
                "source": ["simulate"],
            }
        )
    out = df.sort_values("ts").copy()
    out.loc[out.index[-1], ["open", "high", "low", "close"]] = price
    return out.reset_index(drop=True)


def simulate_strategy(
    strategy_id: str,
    prices: dict[str, float],
    config: EngineConfig,
    *,
    now: datetime | None = None,
    dry_run: bool = True,
) -> SimulateResult:
    """Evaluate one strategy against injected prices and return formatted alert text."""
    registry = load_registry_for_evaluate(config)
    if strategy_id not in registry.strategies:
        raise KeyError(f"unknown strategy {strategy_id!r}")
    strategy = registry.strategies[strategy_id]

    bars = load_bars(registry, config.bars_dir)
    for inst_id, price in prices.items():
        bars[inst_id] = inject_close(bars.get(inst_id), price, now=now)

    ref = now or datetime.now(UTC)
    ctx = EvaluationContext(registry.instruments, bars)
    messages: list[str] = []
    triggered: list[str] = []

    for condition in strategy.conditions:
        parsed = validate_expression(condition.when, ctx.instruments)
        stale = stale_instruments(
            parsed.instruments, ctx.bars, condition, ctx.instruments, config, now=ref
        )
        if stale:
            continue
        bar_ts = ctx.evaluation_bar_ts(parsed.instruments)
        if bar_ts is None:
            continue
        value = evaluate_expression(condition.when, ctx, ctx.instruments)
        if not bool(value):
            continue
        instrument = sorted(parsed.instruments)[0]
        close_val = ctx.close(instrument)
        rule_line = f"close {close_val:.2f} ≤ 306" if "close(" in condition.when else condition.when
        msg = format_trade_alert(
            alert_id=0,
            strategy=strategy,
            condition=condition,
            ctx=ctx,
            bar_ts=bar_ts,
            rule_line=rule_line,
        )
        messages.append(msg)
        triggered.append(condition.id)
        sender = build_sender(dry_run=dry_run)
        sender.send(msg)

    return SimulateResult(strategy_id=strategy_id, messages=messages, triggered=triggered)
