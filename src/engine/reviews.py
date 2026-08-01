"""Review recording and review-driven KILL rule (§8.2)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from engine.ledger import append as ledger_append
from engine.models import ConditionKind, StrategyManifest
from engine.store import db as dbmod

ReviewVerdict = Literal["intact", "shaky", "falsified"]
VALID_VERDICTS: frozenset[str] = frozenset({"intact", "shaky", "falsified"})


@dataclass
class ReviewWalkResult:
    kill_triggered: bool
    alert_id: int | None = None
    messages: list[str] | None = None


def review_kill_rule(verdicts: list[str]) -> bool:
    """v1 fixed rule: any premise falsified, or ≥2 shaky → KILL."""
    if any(v == "falsified" for v in verdicts):
        return True
    return sum(1 for v in verdicts if v == "shaky") >= 2


def submit_review_walk(
    conn,
    strategy: StrategyManifest,
    verdicts: dict[str, str],
    *,
    actor: str = "user",
    now: datetime | None = None,
) -> ReviewWalkResult:
    """Record premise verdicts from a review walk and apply the review-KILL rule."""
    ref = _as_utc(now or datetime.now(UTC))
    expected = {p.id for p in strategy.premises}
    provided = set(verdicts.keys())
    if expected != provided:
        missing = sorted(expected - provided)
        extra = sorted(provided - expected)
        parts = []
        if missing:
            parts.append(f"missing verdicts for {missing}")
        if extra:
            parts.append(f"unknown premises {extra}")
        raise ValueError("; ".join(parts))

    for premise_id, verdict in verdicts.items():
        if verdict not in VALID_VERDICTS:
            raise ValueError(f"invalid verdict {verdict!r} for premise {premise_id!r}")
        dbmod.insert_review(
            conn,
            strategy_id=strategy.id,
            premise_id=premise_id,
            verdict=verdict,
            ts=ref,
        )

    ledger_append(
        conn,
        kind="review_completed",
        strategy_id=strategy.id,
        actor=actor,
        body={"premise_verdicts": dict(verdicts)},
    )

    _mark_pending_catalysts_reviewed(conn, strategy.id, ref)

    verdict_list = [verdicts[p.id] for p in strategy.premises]
    if not review_kill_rule(verdict_list):
        return ReviewWalkResult(kill_triggered=False)

    alert_id = fire_review_kill_alert(conn, strategy, ref)
    ledger_append(
        conn,
        kind="review_kill",
        strategy_id=strategy.id,
        ref_alert_id=alert_id,
        actor="engine",
        body={"premise_verdicts": dict(verdicts)},
    )
    return ReviewWalkResult(kill_triggered=True, alert_id=alert_id)


def fire_review_kill_alert(
    conn,
    strategy: StrategyManifest,
    now: datetime,
) -> int:
    """Insert a KILL alert driven by review verdicts (not expression evaluation)."""
    kill = next((c for c in strategy.conditions if c.kind == ConditionKind.KILL), None)
    condition_id = kill.id if kill is not None else None
    action = kill.action if kill is not None else "KILL — review verdicts breached"
    payload = json.dumps(
        {
            "strategy_id": strategy.id,
            "condition_id": condition_id,
            "kind": ConditionKind.KILL.value,
            "source": "review",
            "action": action,
            "bar_ts": now.isoformat(),
        }
    )
    cur = conn.execute(
        """
        INSERT INTO alerts (ts, strategy_id, condition_id, kind, payload_json, delivered)
        VALUES (?, ?, ?, ?, ?, 0)
        """,
        (now.isoformat(), strategy.id, condition_id, ConditionKind.KILL.value, payload),
    )
    conn.commit()
    return int(cur.lastrowid)


def _mark_pending_catalysts_reviewed(conn, strategy_id: str, reviewed_at: datetime) -> None:
    for row in dbmod.list_catalysts(conn, strategy_id):
        if row["review"] != "required":
            continue
        if row["reviewed_at"] is not None:
            continue
        dbmod.mark_catalyst_reviewed(conn, int(row["id"]), reviewed_at)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
