"""Alert message templates (§10)."""

from __future__ import annotations

from datetime import datetime

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.models import ConditionSpec, StrategyManifest


def format_trade_alert(
    *,
    alert_id: int,
    strategy: StrategyManifest,
    condition: ConditionSpec,
    ctx: EvaluationContext,
    bar_ts: datetime,
    data_fresh: bool = True,
    rule_line: str | None = None,
) -> str:
    """Format a trade alert matching the §10 template."""
    parsed = validate_expression(condition.when, ctx.instruments)
    instrument = sorted(parsed.instruments)[0] if parsed.instruments else "?"
    bar_date = bar_ts.strftime("%Y-%m-%d")
    fresh_txt = "fresh" if data_fresh else "stale"
    if rule_line is None:
        rule_line = _default_rule_line(condition, ctx, instrument)

    return (
        f"[{condition.kind.value}] {instrument} — {condition.id}\n"
        f"{rule_line}   (bar {bar_date}, data {fresh_txt})\n"
        f"Action on file: {condition.action}\n"
        f"strategy: {strategy.id}     /ack {alert_id}   /override {alert_id} <reason>"
    )


def format_data_stale_alert(*, alert_id: int, instrument_id: str) -> str:
    return (
        f"[DATA_STALE] {instrument_id}\n"
        f"Evaluation skipped — newest bar is older than the freshness grace.\n"
        f"/ack {alert_id}"
    )


def _format_date(value) -> str:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def format_catalyst_warning(
    *,
    strategy_id: str,
    event: str,
    catalyst_date,
    days_until: int,
) -> str:
    date_str = _format_date(catalyst_date)
    return (
        f"[CATALYST] {strategy_id} — {event}\n"
        f"Event in {days_until} day(s) on {date_str}.\n"
        f"Prepare for /review {strategy_id} after the event."
    )


def format_catalyst_review_prompt(
    *,
    strategy_id: str,
    event: str,
    catalyst_date,
) -> str:
    date_str = _format_date(catalyst_date)
    return (
        f"[REVIEW] {strategy_id} — {event}\n"
        f"Event was on {date_str}. Walk premises with /review {strategy_id}."
    )


def format_review_kill_alert(*, alert_id: int, strategy_id: str, action: str) -> str:
    return (
        f"[KILL] {strategy_id} — review verdicts breached\n"
        f"Action on file: {action}\n"
        f"strategy: {strategy_id}     /ack {alert_id}   /override {alert_id} <reason>"
    )


def format_hygiene_nudge(*, strategy_id: str, reason: str) -> str:
    return (
        f"[HYGIENE] {strategy_id}\n"
        f"{reason}\n"
        f"Consider /review {strategy_id} or update the manifest."
    )


def _default_rule_line(condition: ConditionSpec, ctx: EvaluationContext, instrument: str) -> str:
    when = condition.when
    if when.startswith("close("):
        close_val = ctx.close(instrument)
        return f"close {close_val:.2f} — {when}"
    return when
