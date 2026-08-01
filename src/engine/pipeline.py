"""End-to-end pipeline: ingest → process → evaluate → dispatch (§9)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.config import EngineConfig
from engine.dispatch import dispatch_pending_alerts
from engine.evaluate import evaluate_all, load_bars, load_registry_for_evaluate
from engine.ingest import ingest_all
from engine.notify.format import format_trade_alert
from engine.notify.telegram import MessageSender, build_sender
from engine.process import process_all
from engine.registry import Registry
from engine.series_ingest import ingest_all_series
from engine.store import db as dbmod


@dataclass
class PipelineResult:
    ingested: int
    processed: int
    alerts_fired: int
    alerts_delivered: int
    alerts_failed: int


def run_pipeline(
    config: EngineConfig,
    *,
    registry: Registry | None = None,
    fixture_root: Path | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
    sender: MessageSender | None = None,
) -> PipelineResult:
    """Run the full hourly pipeline job."""
    ref = now or datetime.now(UTC)
    reg = registry or load_registry_for_evaluate(config)
    ingest_results = ingest_all(reg, config, fixture_root=fixture_root)
    ingest_ok = sum(1 for r in ingest_results if r.ok)
    series_results = ingest_all_series(reg, config, fixture_root=fixture_root)
    ingest_ok += sum(1 for r in series_results if r.ok)

    process_results = process_all(reg, config, now=ref)
    process_ok = sum(1 for r in process_results if r.ok)

    eval_result = evaluate_all(reg, config, now=ref, dry_run=dry_run)
    message_sender = sender or build_sender(dry_run=dry_run)

    delivered = failed = 0
    if dry_run:
        _emit_dry_run_alerts(reg, config, eval_result, message_sender)
    else:
        conn = dbmod.init_db(config.db_path)
        try:
            delivered, failed = dispatch_pending_alerts(
                conn, reg, config.bars_dir, message_sender
            )
        finally:
            conn.close()

    return PipelineResult(
        ingested=ingest_ok,
        processed=process_ok,
        alerts_fired=eval_result.alerts_fired,
        alerts_delivered=delivered,
        alerts_failed=failed,
    )


def _emit_dry_run_alerts(registry, config, eval_result, sender) -> None:
    bars = load_bars(registry, config.bars_dir)
    ctx = EvaluationContext(registry.instruments, bars)
    for outcome in eval_result.outcomes:
        if not outcome.fired:
            continue
        strategy = registry.strategies[outcome.strategy_id]
        condition = next(c for c in strategy.conditions if c.id == outcome.condition_id)
        parsed = validate_expression(condition.when, ctx.instruments)
        bar_ts = ctx.evaluation_bar_ts(parsed.instruments)
        if bar_ts is None:
            continue
        text = format_trade_alert(
            alert_id=0,
            strategy=strategy,
            condition=condition,
            ctx=ctx,
            bar_ts=bar_ts,
        )
        sender.send(text)
