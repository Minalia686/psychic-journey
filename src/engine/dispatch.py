"""Deliver undelivered alerts via the configured notifier (§10)."""

from __future__ import annotations

import sqlite3

from engine.evaluate import load_bars
from engine.notify.telegram import MessageSender, format_alert_for_delivery
from engine.registry import Registry
from engine.store import db as dbmod


def dispatch_pending_alerts(
    conn: sqlite3.Connection,
    registry: Registry,
    bars_dir,
    sender: MessageSender,
) -> tuple[int, int]:
    """Attempt delivery for all undelivered alerts.

    Returns ``(delivered_count, failed_count)``.
    """
    bars = load_bars(registry, bars_dir)
    delivered = 0
    failed = 0
    for alert_id in dbmod.list_undelivered_alert_ids(conn):
        text = format_alert_for_delivery(
            conn,
            alert_id,
            registry_strategies=registry.strategies,
            registry_instruments=registry.instruments,
            bars=bars,
        )
        if text is None:
            failed += 1
            continue
        if sender.send(text):
            dbmod.mark_alert_delivered(conn, alert_id)
            delivered += 1
        else:
            failed += 1
    return delivered, failed
