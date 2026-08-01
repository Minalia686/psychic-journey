"""Evaluation orchestration across strategies and conditions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.conditions.lifecycle import LifecycleOutcome, evaluate_condition
from engine.config import EngineConfig
from engine.models import Resolution
from engine.notify.format import format_trade_alert
from engine.notify.telegram import build_sender
from engine.registry import Registry, load_and_validate
from engine.series_ingest import load_series_data
from engine.store import bars as barsmod
from engine.store import db as dbmod


@dataclass
class EvaluateResult:
    outcomes: list[LifecycleOutcome]
    alerts_fired: int


def load_bars(
    registry: Registry,
    bars_dir: Path,
    *,
    resolution: Resolution = Resolution.D1,
) -> dict[str, pd.DataFrame]:
    loaded: dict[str, pd.DataFrame] = {}
    for inst_id in registry.instruments:
        path = barsmod.parquet_path(bars_dir, inst_id, resolution)
        loaded[inst_id] = barsmod.read_bars(path)
    return loaded


def load_bars_by_resolution(
    registry: Registry,
    bars_dir: Path,
    resolutions: set[Resolution] | None = None,
) -> dict[Resolution, dict[str, pd.DataFrame]]:
    """Load canonical bars keyed by resolution."""
    if resolutions is None:
        resolutions = {Resolution.D1}
    return {res: load_bars(registry, bars_dir, resolution=res) for res in resolutions}


def evaluate_all(
    registry: Registry,
    config: EngineConfig,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
    dispatch: bool = True,
) -> EvaluateResult:
    conn = dbmod.init_db(config.db_path)
    resolutions = {
        condition.resolution
        for strategy in registry.strategies.values()
        for condition in strategy.conditions
    }
    bars_by_resolution = load_bars_by_resolution(registry, config.bars_dir, resolutions)
    series_data = load_series_data(registry, config.series_dir)
    outcomes: list[LifecycleOutcome] = []
    alerts_fired = 0
    try:
        for strategy in registry.strategies.values():
            for condition in strategy.conditions:
                bars = bars_by_resolution.get(condition.resolution, {})
                ctx = EvaluationContext(
                    registry.instruments,
                    bars,
                    series=series_data,
                    series_specs=registry.series,
                    resolution=condition.resolution,
                )
                if dry_run:
                    outcome = _evaluate_dry_run(strategy, condition, ctx, config, now=now)
                else:
                    outcome = evaluate_condition(
                        conn,
                        strategy,
                        condition,
                        ctx,
                        config,
                        now=now,
                    )
                outcomes.append(outcome)
                if outcome.fired:
                    alerts_fired += 1
        if not dry_run and dispatch and alerts_fired:
            from engine.dispatch import dispatch_pending_alerts

            dispatch_pending_alerts(conn, registry, config.bars_dir, build_sender(dry_run=False))
    finally:
        conn.close()
    return EvaluateResult(outcomes=outcomes, alerts_fired=alerts_fired)


def _evaluate_dry_run(strategy, condition, ctx, config, *, now=None) -> LifecycleOutcome:
    from engine.conditions.dsl import validate_expression
    from engine.conditions.evaluator import evaluate_expression
    from engine.conditions.freshness import stale_instruments, stale_series

    ref = now or datetime.now(UTC)
    parsed = validate_expression(
        condition.when,
        ctx.instruments,
        ctx.series_specs or None,
    )
    stale = stale_instruments(
        parsed.instruments,
        ctx.bars,
        condition,
        ctx.instruments,
        config,
        now=ref,
    )
    if stale:
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=True,
            skip_reason="stale",
        )
    stale_s = stale_series(
        parsed.series_ids,
        ctx.series_data,
        ctx.series_specs,
        now=ref,
    )
    if stale_s:
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=True,
            skip_reason="stale",
        )
    bar_ts = ctx.evaluation_bar_ts(parsed.instruments)
    if bar_ts is None and parsed.series_ids:
        bar_ts = ctx.evaluation_series_ts(parsed.series_ids)
    if bar_ts is None:
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=True,
            skip_reason="no_bars",
        )
    expr_value = evaluate_expression(condition.when, ctx, ctx.instruments)
    would_fire = bool(expr_value)
    return LifecycleOutcome(
        strategy.id,
        condition.id,
        fired=would_fire,
        skipped=False,
        expr_value=expr_value,
    )


def format_alert(
    outcome: LifecycleOutcome,
    strategy,
    condition,
    *,
    ctx: EvaluationContext | None = None,
    alert_id: int | None = None,
) -> str:
    if ctx is None or alert_id is None:
        return (
            f"[{condition.kind.value}] {condition.id} — "
            f"strategy={strategy.id} expr={condition.when!r} "
            f"value={outcome.expr_value!r} action={condition.action!r}"
        )
    parsed = validate_expression(condition.when, ctx.instruments)
    bar_ts = ctx.evaluation_bar_ts(parsed.instruments)
    if bar_ts is None:
        bar_ts = datetime.now(UTC)
    instrument = sorted(parsed.instruments)[0] if parsed.instruments else "?"
    close_val = ctx.close(instrument)
    rule_line = f"close {close_val:.2f} ≤ 306" if "close(" in condition.when else condition.when
    return format_trade_alert(
        alert_id=alert_id or 0,
        strategy=strategy,
        condition=condition,
        ctx=ctx,
        bar_ts=bar_ts,
        rule_line=rule_line,
    )


def load_registry_for_evaluate(config: EngineConfig) -> Registry:
    result = load_and_validate(
        config.instruments_path,
        config.strategies_dir,
        config.series_path,
    )
    if not result.ok:
        joined = "; ".join(result.errors)
        raise ValueError(f"cannot evaluate with invalid registry: {joined}")
    return result.registry
