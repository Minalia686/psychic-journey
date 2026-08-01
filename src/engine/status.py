"""Compact strategy status report (``engine status``)."""

from __future__ import annotations

from datetime import UTC, datetime

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.conditions.evaluator import evaluate_expression
from engine.conditions.freshness import stale_instruments
from engine.config import EngineConfig
from engine.evaluate import load_bars, load_registry_for_evaluate
from engine.store import bars as barsmod


def build_status_report(config: EngineConfig, *, now: datetime | None = None) -> str:
    """Return a compact text table of strategy state, triggers and freshness."""
    registry = load_registry_for_evaluate(config)
    bars = load_bars(registry, config.bars_dir)
    ctx = EvaluationContext(registry.instruments, bars)
    ref = now or datetime.now(UTC)

    header = f"{'strategy':<18} {'state':<12} {'nearest':<28} {'freshness'}"
    lines = [header, "-" * len(header)]

    for strategy in registry.strategies.values():
        nearest = _nearest_trigger(strategy, ctx, config, ref)
        fresh = _strategy_freshness(strategy, ctx, config, ref)
        lines.append(
            f"{strategy.id:<18} {strategy.state.value:<12} {nearest:<28} {fresh}"
        )
    return "\n".join(lines)


def _nearest_trigger(strategy, ctx, config, now) -> str:
    best: tuple[float, str] | None = None
    for condition in strategy.conditions:
        parsed = validate_expression(condition.when, ctx.instruments)
        if stale_instruments(
            parsed.instruments, ctx.bars, condition, ctx.instruments, config, now=now
        ):
            continue
        try:
            value = evaluate_expression(condition.when, ctx, ctx.instruments)
        except Exception:
            continue
        if isinstance(value, bool):
            dist = 0.0 if value else 1.0
        elif isinstance(value, (int, float)):
            dist = abs(float(value))
        else:
            dist = 1.0
        label = f"{condition.id} ({condition.kind.value})"
        if best is None or dist < best[0]:
            best = (dist, label)
    return best[1] if best else "—"


def _strategy_freshness(strategy, ctx, config, now) -> str:
    ages: list[float] = []
    for inst_id in strategy.instruments:
        df = ctx.bars.get(inst_id)
        age = barsmod.bar_age_hours(df, now=now) if df is not None else None
        if age is not None:
            ages.append(age)
    if not ages:
        return "no data"
    worst = max(ages)
    return "fresh" if worst <= config.daily_grace_hours else "stale"
