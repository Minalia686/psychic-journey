"""Condition trigger lifecycle: armed → fired → cooldown → re-arm (§8.2)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.conditions.evaluator import evaluate_expression
from engine.conditions.freshness import (
    record_data_stale_alert,
    record_series_stale_alert,
    stale_instruments,
    stale_series,
)
from engine.config import EngineConfig
from engine.durations import parse_duration
from engine.ledger import append as ledger_append
from engine.models import ConditionSpec, StrategyManifest
from engine.store import db as dbmod


class ConditionStatus(str, Enum):
    ARMED = "armed"
    FIRED = "fired"
    COOLDOWN = "cooldown"
    DONE = "done"


@dataclass
class LifecycleOutcome:
    strategy_id: str
    condition_id: str
    fired: bool
    skipped: bool
    skip_reason: str | None = None
    alert_id: int | None = None
    expr_value: bool | float | None = None


@dataclass
class _RuntimeState:
    status: ConditionStatus
    last_fired_at: datetime | None
    cooldown_until: datetime | None
    last_eval_bar_ts: datetime | None


def evaluate_condition(
    conn,
    strategy: StrategyManifest,
    condition: ConditionSpec,
    ctx: EvaluationContext,
    config: EngineConfig,
    *,
    now: datetime | None = None,
) -> LifecycleOutcome:
    """Evaluate one condition through the lifecycle state machine."""
    ref = _as_utc(now or datetime.now(UTC))
    parsed = validate_expression(
        condition.when,
        ctx.instruments,
        ctx.series_specs or None,
    )
    state = _load_state(conn, strategy.id, condition.id)

    state = _advance_cooldown(state, condition, ref)
    if state.status == ConditionStatus.DONE:
        return LifecycleOutcome(
            strategy.id, condition.id, fired=False, skipped=True, skip_reason="done"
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
        for inst_id in stale:
            record_data_stale_alert(conn, inst_id, now=ref)
        return LifecycleOutcome(
            strategy.id, condition.id, fired=False, skipped=True, skip_reason="stale"
        )

    stale_s = stale_series(
        parsed.series_ids,
        ctx.series_data,
        ctx.series_specs,
        now=ref,
    )
    if stale_s:
        for series_id in stale_s:
            record_series_stale_alert(conn, series_id, now=ref)
        return LifecycleOutcome(
            strategy.id, condition.id, fired=False, skipped=True, skip_reason="stale"
        )

    if state.status == ConditionStatus.COOLDOWN:
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=True,
            skip_reason="cooldown",
        )

    bar_ts = ctx.evaluation_bar_ts(parsed.instruments)
    if bar_ts is None and parsed.series_ids:
        bar_ts = ctx.evaluation_series_ts(parsed.series_ids)
    if bar_ts is None:
        return LifecycleOutcome(
            strategy.id, condition.id, fired=False, skipped=True, skip_reason="no_bars"
        )

    if state.last_eval_bar_ts is not None and bar_ts == state.last_eval_bar_ts:
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=True,
            skip_reason="same_bar",
        )

    expr_value = evaluate_expression(condition.when, ctx, ctx.instruments)
    state.last_eval_bar_ts = bar_ts
    _save_state(conn, strategy.id, condition.id, state)

    if state.status != ConditionStatus.ARMED:
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=False,
            expr_value=expr_value,
        )

    if not bool(expr_value):
        return LifecycleOutcome(
            strategy.id,
            condition.id,
            fired=False,
            skipped=False,
            expr_value=expr_value,
        )

    alert_id = _fire_alert(conn, strategy, condition, expr_value, bar_ts, ref)
    ledger_append(
        conn,
        kind="alert_fired",
        strategy_id=strategy.id,
        ref_alert_id=alert_id,
        actor="engine",
        body={
            "condition_id": condition.id,
            "kind": condition.kind.value,
            "expression": condition.when,
            "action": condition.action,
            "bar_ts": bar_ts.isoformat(),
        },
    )

    state.status = ConditionStatus.COOLDOWN
    state.last_fired_at = ref
    state.cooldown_until = ref + parse_duration(condition.cooldown)
    _save_state(conn, strategy.id, condition.id, state)

    return LifecycleOutcome(
        strategy.id,
        condition.id,
        fired=True,
        skipped=False,
        alert_id=alert_id,
        expr_value=expr_value,
    )


def _fire_alert(
    conn,
    strategy: StrategyManifest,
    condition: ConditionSpec,
    expr_value: bool | float,
    bar_ts: datetime,
    now: datetime,
) -> int:
    payload = json.dumps(
        {
            "strategy_id": strategy.id,
            "condition_id": condition.id,
            "kind": condition.kind.value,
            "expression": condition.when,
            "expr_value": expr_value,
            "action": condition.action,
            "bar_ts": bar_ts.isoformat(),
        }
    )
    cur = conn.execute(
        """
        INSERT INTO alerts (ts, strategy_id, condition_id, kind, payload_json, delivered)
        VALUES (?, ?, ?, ?, ?, 0)
        """,
        (now.isoformat(), strategy.id, condition.id, condition.kind.value, payload),
    )
    conn.commit()
    return int(cur.lastrowid)


def _advance_cooldown(
    state: _RuntimeState,
    condition: ConditionSpec,
    now: datetime,
) -> _RuntimeState:
    if state.status != ConditionStatus.COOLDOWN:
        return state
    if state.cooldown_until is None or now < state.cooldown_until:
        return state
    state.status = ConditionStatus.ARMED if condition.repeat else ConditionStatus.DONE
    state.cooldown_until = None
    return state


def _load_state(conn, strategy_id: str, condition_id: str) -> _RuntimeState:
    row = dbmod.get_condition_state(conn, strategy_id, condition_id)
    if row is None:
        return _RuntimeState(
            status=ConditionStatus.ARMED,
            last_fired_at=None,
            cooldown_until=None,
            last_eval_bar_ts=None,
        )
    return _RuntimeState(
        status=ConditionStatus(row["status"]),
        last_fired_at=_parse_ts(row["last_fired_at"]),
        cooldown_until=_parse_ts(row["cooldown_until"]),
        last_eval_bar_ts=_parse_ts(row["last_eval_bar_ts"]),
    )


def _save_state(conn, strategy_id: str, condition_id: str, state: _RuntimeState) -> None:
    dbmod.upsert_condition_state(
        conn,
        strategy_id,
        condition_id,
        status=state.status.value,
        last_fired_at=state.last_fired_at,
        cooldown_until=state.cooldown_until,
        last_eval_bar_ts=state.last_eval_bar_ts,
    )


def _parse_ts(value: str | None) -> datetime | None:
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
