"""Weekly hygiene nudges: stale thesis and old research manifests (§9)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine.config import EngineConfig
from engine.models import StrategyState
from engine.notify.format import format_hygiene_nudge
from engine.notify.telegram import MessageSender
from engine.registry import Registry
from engine.store import db as dbmod

RESEARCH_STALE_DAYS = 30


@dataclass
class HygieneResult:
    nudges_sent: int
    messages: list[str]


def run_hygiene(
    conn,
    registry: Registry,
    config: EngineConfig,
    sender: MessageSender,
    *,
    now: datetime | None = None,
) -> HygieneResult:
    """Send nudges for stale thesis reviews and long-running research strategies."""
    ref = _as_utc(now or datetime.now(UTC))
    messages: list[str] = []
    sent = 0

    for strategy in registry.strategies.values():
        if strategy.state == StrategyState.RESEARCH:
            if _research_manifest_stale(strategy.id, config, ref):
                text = format_hygiene_nudge(
                    strategy_id=strategy.id,
                    reason=f"research manifest unchanged for >{RESEARCH_STALE_DAYS} days",
                )
                if sender.send(text):
                    messages.append(text)
                    sent += 1
            continue

        last = dbmod.last_review_ts(conn, strategy.id)
        stale_after = timedelta(days=strategy.review_staleness_days)
        if last is None or (ref - last) > stale_after:
            days = strategy.review_staleness_days
            reason = (
                "no review on record"
                if last is None
                else f"last review {last.date().isoformat()} (> {days}d ago)"
            )
            text = format_hygiene_nudge(strategy_id=strategy.id, reason=reason)
            if sender.send(text):
                messages.append(text)
                sent += 1

    return HygieneResult(nudges_sent=sent, messages=messages)


def _research_manifest_stale(strategy_id: str, config: EngineConfig, now: datetime) -> bool:
    strategies_dir = Path(config.strategies_dir)
    for path in strategies_dir.glob("*.yaml"):
        if path.stem.replace("_", "-") == strategy_id or _manifest_id(path) == strategy_id:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            return (now - mtime) > timedelta(days=RESEARCH_STALE_DAYS)
    return False


def _manifest_id(path: Path) -> str | None:
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(data, dict) and "id" in data:
        return str(data["id"])
    return None


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
