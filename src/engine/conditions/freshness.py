"""Data-freshness gate (§8.2) — stale data never produces trade signals."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pandas as pd

from engine.config import EngineConfig
from engine.durations import duration_hours
from engine.models import ConditionSpec, Instrument, Resolution
from engine.store import bars as barsmod


def max_bar_age_hours(
    condition: ConditionSpec,
    instrument: Instrument,
    config: EngineConfig,
) -> float:
    """Return the maximum allowed age (hours) for the newest bar."""
    if condition.resolution == Resolution.H1:
        return float(config.intraday_grace_multiple)
    if instrument.calendar in {"24x7", "24x5"}:
        return duration_hours(condition.freshness)
    return config.daily_grace_hours


def is_data_fresh(
    df: pd.DataFrame,
    *,
    max_age_hours: float,
    now: datetime | None = None,
) -> bool:
    age = barsmod.bar_age_hours(df, now=now)
    if age is None:
        return False
    return age <= max_age_hours


def stale_instruments(
    instrument_ids: set[str],
    bars: dict[str, pd.DataFrame],
    condition: ConditionSpec,
    instruments: dict[str, Instrument],
    config: EngineConfig,
    *,
    now: datetime | None = None,
) -> list[str]:
    stale: list[str] = []
    for inst_id in sorted(instrument_ids):
        inst = instruments[inst_id]
        df = bars.get(inst_id, pd.DataFrame())
        limit = max_bar_age_hours(condition, inst, config)
        if not is_data_fresh(df, max_age_hours=limit, now=now):
            stale.append(inst_id)
    return stale


def record_data_stale_alert(
    conn,
    instrument_id: str,
    *,
    now: datetime | None = None,
) -> int | None:
    """Insert a DATA_STALE alert at most once per instrument per UTC day."""
    ref = now or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    else:
        ref = ref.astimezone(UTC)
    day_prefix = ref.date().isoformat()
    existing = conn.execute(
        """
        SELECT id FROM alerts
        WHERE kind = 'DATA_STALE'
          AND ts LIKE ?
          AND payload_json LIKE ?
        LIMIT 1
        """,
        (f"{day_prefix}%", f"%{instrument_id}%"),
    ).fetchone()
    if existing is not None:
        return None

    payload = json.dumps({"instrument_id": instrument_id, "kind": "DATA_STALE"})
    cur = conn.execute(
        """
        INSERT INTO alerts (ts, strategy_id, condition_id, kind, payload_json, delivered)
        VALUES (?, '', NULL, 'DATA_STALE', ?, 0)
        """,
        (ref.isoformat(), payload),
    )
    conn.commit()
    return int(cur.lastrowid)
