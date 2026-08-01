"""Append-only ledger writes (§5)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any


def append(
    conn: sqlite3.Connection,
    *,
    kind: str,
    body: dict[str, Any],
    strategy_id: str | None = None,
    ref_alert_id: int | None = None,
    actor: str | None = None,
) -> int:
    """Insert one ledger row. Payloads are never updated or deleted."""
    ts = datetime.now(UTC).isoformat()
    cur = conn.execute(
        """
        INSERT INTO ledger (ts, kind, strategy_id, ref_alert_id, actor, body_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            ts,
            kind,
            strategy_id,
            ref_alert_id,
            actor,
            json.dumps(body),
        ),
    )
    conn.commit()
    return int(cur.lastrowid)
