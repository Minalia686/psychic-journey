"""Weekly per-strategy digest (§9, §10)."""

from __future__ import annotations

from datetime import UTC, datetime

from engine.catalysts import next_catalyst
from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.conditions.evaluator import evaluate_expression
from engine.conditions.freshness import stale_instruments
from engine.config import EngineConfig
from engine.evaluate import load_bars, load_registry_for_evaluate
from engine.notify.telegram import MessageSender
from engine.registry import Registry


def build_digest(
    registry: Registry,
    config: EngineConfig,
    *,
    now: datetime | None = None,
) -> str:
    """Build the weekly digest text for all strategies."""
    ref = now or datetime.now(UTC)
    bars = load_bars(registry, config.bars_dir)
    ctx = EvaluationContext(registry.instruments, bars)

    lines = [f"Weekly digest ({ref.strftime('%Y-%m-%d')})", ""]
    for strategy in sorted(registry.strategies.values(), key=lambda s: s.id):
        nearest = _distance_to_nearest_trigger(strategy, ctx, config, ref)
        catalyst = next_catalyst(strategy)
        catalyst_txt = (
            f"{catalyst[1]} ({catalyst[0].isoformat()})" if catalyst else "—"
        )
        lines.append(f"• {strategy.id}")
        lines.append(f"  state: {strategy.state.value}")
        lines.append(f"  nearest trigger: {nearest}")
        lines.append(f"  next catalyst: {catalyst_txt}")
        lines.append("")
    return "\n".join(lines).rstrip()


def send_digest(
    registry: Registry,
    config: EngineConfig,
    sender: MessageSender,
    *,
    now: datetime | None = None,
) -> str:
    """Build and send the weekly digest. Returns the digest text."""
    text = build_digest(registry, config, now=now)
    sender.send(text)
    return text


def _distance_to_nearest_trigger(strategy, ctx, config, now) -> str:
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
            pct = 0.0 if value else 100.0
        elif isinstance(value, (int, float)):
            pct = abs(float(value)) * 100.0
        else:
            pct = 100.0
        label = f"{condition.id} ({pct:.0f}%)"
        if best is None or pct < best[0]:
            best = (pct, label)
    return best[1] if best else "—"


def load_registry_for_digest(config: EngineConfig) -> Registry:
    return load_registry_for_evaluate(config)
