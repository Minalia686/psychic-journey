"""Catalyst calendar loop: T-3 warning and T+1 review prompt (§9)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from engine.config import EngineConfig
from engine.models import StrategyManifest
from engine.notify.format import format_catalyst_review_prompt, format_catalyst_warning
from engine.notify.telegram import MessageSender
from engine.registry import Registry
from engine.store import db as dbmod


@dataclass
class CatalystCheckResult:
    warnings_sent: int
    review_prompts_sent: int
    messages: list[str]


def sync_catalysts(conn, registry: Registry) -> int:
    """Upsert catalyst rows from strategy manifests. Returns rows added."""
    added = 0
    for strategy in registry.strategies.values():
        for catalyst in strategy.catalysts:
            date_str = catalyst.date.isoformat()
            existing = dbmod.get_catalyst_by_strategy_date(conn, strategy.id, date_str)
            if existing is None:
                dbmod.upsert_catalyst(
                    conn,
                    strategy_id=strategy.id,
                    date=date_str,
                    event=catalyst.event,
                    review=catalyst.review,
                )
                added += 1
    return added


def run_catalyst_check(
    conn,
    registry: Registry,
    config: EngineConfig,
    sender: MessageSender,
    *,
    now: datetime | None = None,
) -> CatalystCheckResult:
    """Daily job: T-3 warnings and T+1 review prompts."""
    ref = _as_utc(now or datetime.now(UTC))
    today = ref.date()
    sync_catalysts(conn, registry)

    warnings = 0
    prompts = 0
    messages: list[str] = []

    for strategy in registry.strategies.values():
        for row in dbmod.list_catalysts(conn, strategy.id):
            catalyst_date = date.fromisoformat(row["date"])
            days = (catalyst_date - today).days
            catalyst_id = int(row["id"])

            if days == 3 and row["warned_at"] is None:
                text = format_catalyst_warning(
                    strategy_id=strategy.id,
                    event=row["event"],
                    catalyst_date=catalyst_date,
                    days_until=days,
                )
                if sender.send(text):
                    dbmod.mark_catalyst_warned(conn, catalyst_id, ref)
                    warnings += 1
                    messages.append(text)

            if days == -1 and row["review"] == "required" and row["reviewed_at"] is None:
                text = format_catalyst_review_prompt(
                    strategy_id=strategy.id,
                    event=row["event"],
                    catalyst_date=catalyst_date,
                )
                if sender.send(text):
                    prompts += 1
                    messages.append(text)

    return CatalystCheckResult(
        warnings_sent=warnings,
        review_prompts_sent=prompts,
        messages=messages,
    )


def next_catalyst(strategy: StrategyManifest) -> tuple[date, str] | None:
    """Return the next upcoming catalyst (date, event) for a strategy."""
    today = datetime.now(UTC).date()
    upcoming = [(c.date, c.event) for c in strategy.catalysts if c.date >= today]
    if not upcoming:
        return None
    upcoming.sort(key=lambda item: item[0])
    return upcoming[0]


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
