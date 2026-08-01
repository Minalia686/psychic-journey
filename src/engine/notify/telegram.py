"""Telegram notification and bot command handlers."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from engine.conditions.context import EvaluationContext
from engine.env import load_dotenv
from engine.ledger import append as ledger_append
from engine.models import StrategyManifest
from engine.notify.format import format_data_stale_alert, format_trade_alert
from engine.store import db as dbmod


class MessageSender(Protocol):
    def send(self, text: str) -> bool: ...


@dataclass(frozen=True)
class TelegramSettings:
    bot_token: str
    chat_id: str


def load_telegram_settings() -> TelegramSettings | None:
    load_dotenv()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return None
    return TelegramSettings(bot_token=token, chat_id=chat_id)


class StdoutSender:
    """Dry-run sender: prints messages to stdout and reports success."""

    def send(self, text: str) -> bool:
        print(text)
        return True


class TelegramSender:
    """Send messages via python-telegram-bot (v21 async API, sync wrapper)."""

    def __init__(self, settings: TelegramSettings) -> None:
        self._settings = settings

    def send(self, text: str) -> bool:
        import asyncio

        from telegram import Bot

        bot = Bot(token=self._settings.bot_token)
        try:
            asyncio.run(bot.send_message(chat_id=self._settings.chat_id, text=text))
            return True
        except Exception:
            return False


def build_sender(*, dry_run: bool = False) -> MessageSender:
    if dry_run:
        return StdoutSender()
    settings = load_telegram_settings()
    if settings is None:
        return StdoutSender()
    return TelegramSender(settings)


def format_alert_for_delivery(
    conn: sqlite3.Connection,
    alert_id: int,
    *,
    registry_strategies: dict[str, StrategyManifest],
    registry_instruments: dict,
    bars: dict,
) -> str | None:
    row = dbmod.get_alert(conn, alert_id)
    if row is None:
        return None
    kind = row["kind"]
    if kind == "DATA_STALE":
        payload = json.loads(row["payload_json"])
        return format_data_stale_alert(alert_id=alert_id, instrument_id=payload["instrument_id"])

    payload = json.loads(row["payload_json"])
    strategy = registry_strategies.get(row["strategy_id"])
    if strategy is None:
        return None
    condition = next((c for c in strategy.conditions if c.id == row["condition_id"]), None)
    if condition is None:
        return None
    ctx = EvaluationContext(registry_instruments, bars)
    bar_ts = datetime.fromisoformat(payload["bar_ts"])
    if bar_ts.tzinfo is None:
        bar_ts = bar_ts.replace(tzinfo=UTC)
    return format_trade_alert(
        alert_id=alert_id,
        strategy=strategy,
        condition=condition,
        ctx=ctx,
        bar_ts=bar_ts,
    )


def handle_ack(conn: sqlite3.Connection, alert_id: int, *, actor: str = "user") -> str:
    row = dbmod.get_alert(conn, alert_id)
    if row is None:
        return f"alert {alert_id} not found"
    ledger_append(
        conn,
        kind="ack",
        strategy_id=row["strategy_id"] or None,
        ref_alert_id=alert_id,
        actor=actor,
        body={"alert_id": alert_id},
    )
    return f"acknowledged alert {alert_id}"


def handle_override(
    conn: sqlite3.Connection,
    alert_id: int,
    reason: str,
    *,
    actor: str = "user",
) -> str:
    if not reason or not reason.strip():
        return "override requires a reason"
    row = dbmod.get_alert(conn, alert_id)
    if row is None:
        return f"alert {alert_id} not found"
    ledger_append(
        conn,
        kind="override",
        strategy_id=row["strategy_id"] or None,
        ref_alert_id=alert_id,
        actor=actor,
        body={"alert_id": alert_id, "reason": reason.strip()},
    )
    return f"override recorded for alert {alert_id}"
