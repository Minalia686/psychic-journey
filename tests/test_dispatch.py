from __future__ import annotations

import json
from datetime import UTC, datetime

from engine.config import EngineConfig
from engine.dispatch import dispatch_pending_alerts
from engine.models import ConditionKind, ConditionSpec, StrategyManifest, StrategyState
from engine.registry import Registry
from engine.store import db as dbmod
from tests.condition_helpers import equity, make_bars


class FailingSender:
    def send(self, text: str) -> bool:
        return False


class SucceedSender:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, text: str) -> bool:
        self.messages.append(text)
        return True


def _registry() -> Registry:
    inst = equity("SAF_PA")
    strategy = StrategyManifest(
        id="test-only",
        instruments=["SAF_PA"],
        state=StrategyState.WATCHING,
        thesis="t",
        premises=[],
        conditions=[
            ConditionSpec(
                id="entry_t1",
                kind=ConditionKind.BUY,
                when="close('SAF_PA') <= 306",
                action="BUY tranche 1 = X% of target",
            ),
            ConditionSpec(
                id="kill",
                kind=ConditionKind.KILL,
                when="close('SAF_PA') > 999999",
                action="Exit",
            ),
        ],
    )
    return Registry(instruments={inst.id: inst}, strategies={strategy.id: strategy})


def _insert_alert(conn, strategy_id: str, condition_id: str) -> int:
    payload = json.dumps(
        {
            "strategy_id": strategy_id,
            "condition_id": condition_id,
            "kind": "BUY",
            "expression": "close('SAF_PA') <= 306",
            "expr_value": True,
            "action": "BUY tranche 1 = X% of target",
            "bar_ts": datetime(2024, 1, 4, tzinfo=UTC).isoformat(),
        }
    )
    cur = conn.execute(
        """
        INSERT INTO alerts (ts, strategy_id, condition_id, kind, payload_json, delivered)
        VALUES (?, ?, ?, 'BUY', ?, 0)
        """,
        (datetime.now(UTC).isoformat(), strategy_id, condition_id, payload),
    )
    conn.commit()
    return int(cur.lastrowid)


def test_dispatch_retries_until_success(tmp_path):
    config = EngineConfig(
        data_dir=tmp_path,
        raw_bars_dir=tmp_path / "raw",
        bars_dir=tmp_path / "bars",
        db_path=tmp_path / "engine.db",
        instruments_path=tmp_path / "instruments.yaml",
        strategies_dir=tmp_path / "strategies",
        rate_limit_rpm=30,
    )
    registry = _registry()
    bars = {"SAF_PA": make_bars("SAF_PA", [305.0], start="2024-01-04")}
    from engine.models import Resolution
    from engine.store import bars as barsmod

    path = barsmod.parquet_path(config.bars_dir, "SAF_PA", Resolution.D1)
    barsmod.write_bars(path, bars["SAF_PA"])

    conn = dbmod.init_db(config.db_path)
    alert_id = _insert_alert(conn, "test-only", "entry_t1")

    delivered, failed = dispatch_pending_alerts(conn, registry, config.bars_dir, FailingSender())
    assert delivered == 0
    assert failed == 1
    row = dbmod.get_alert(conn, alert_id)
    assert row["delivered"] == 0

    sender = SucceedSender()
    delivered, failed = dispatch_pending_alerts(conn, registry, config.bars_dir, sender)
    assert delivered == 1
    assert failed == 0
    row = dbmod.get_alert(conn, alert_id)
    assert row["delivered"] == 1
    assert sender.messages
    assert "[BUY]" in sender.messages[0]

    delivered, failed = dispatch_pending_alerts(conn, registry, config.bars_dir, sender)
    assert delivered == 0
