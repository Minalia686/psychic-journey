from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd

from engine.conditions.context import EvaluationContext
from engine.conditions.freshness import record_data_stale_alert, stale_instruments
from engine.conditions.lifecycle import ConditionStatus, evaluate_condition
from engine.config import EngineConfig
from engine.models import ConditionKind, ConditionSpec, StrategyManifest, StrategyState
from engine.store import db as dbmod
from tests.condition_helpers import equity, make_bars


def pd_timestamp_plus_hours(ts, hours: int) -> datetime:
    dt = pd.to_datetime(ts, utc=True).to_pydatetime()
    return dt + timedelta(hours=hours)


def _config(tmp_path) -> EngineConfig:
    return EngineConfig(
        data_dir=tmp_path,
        raw_bars_dir=tmp_path / "raw",
        bars_dir=tmp_path / "bars",
        db_path=tmp_path / "engine.db",
        instruments_path=tmp_path / "instruments.yaml",
        strategies_dir=tmp_path / "strategies",
        rate_limit_rpm=30,
        daily_grace_hours=18.0,
    )


def _strategy(when: str, *, repeat: bool = False, cooldown: str = "7d") -> StrategyManifest:
    return StrategyManifest(
        id="test-strategy",
        instruments=["SAF_PA"],
        state=StrategyState.WATCHING,
        thesis="test",
        premises=[],
        conditions=[
            ConditionSpec(
                id="entry",
                kind=ConditionKind.BUY,
                when=when,
                action="BUY now",
                cooldown=cooldown,
                repeat=repeat,
            ),
            ConditionSpec(
                id="kill",
                kind=ConditionKind.KILL,
                when="close('SAF_PA') > 999999",
                action="Exit",
            ),
        ],
    )


def test_armed_to_fired_to_cooldown(tmp_path):
    config = _config(tmp_path)
    conn = dbmod.init_db(config.db_path)
    instruments = {"SAF_PA": equity("SAF_PA")}
    bars = {"SAF_PA": make_bars("SAF_PA", [310.0, 305.0, 300.0])}
    ctx = EvaluationContext(instruments, bars)
    strategy = _strategy("close('SAF_PA') <= 306")
    now = datetime(2024, 1, 4, 12, 0, tzinfo=UTC)

    outcome = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    assert outcome.fired is True
    assert outcome.alert_id is not None

    state = dbmod.get_condition_state(conn, strategy.id, "entry")
    assert state["status"] == ConditionStatus.COOLDOWN.value

    second = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    assert second.fired is False
    assert second.skip_reason == "cooldown"


def test_same_bar_skips_second_eval(tmp_path):
    config = _config(tmp_path)
    conn = dbmod.init_db(config.db_path)
    instruments = {"SAF_PA": equity("SAF_PA")}
    bars = {"SAF_PA": make_bars("SAF_PA", [320.0, 315.0], start="2024-01-03")}
    ctx = EvaluationContext(instruments, bars)
    strategy = _strategy("close('SAF_PA') <= 306")
    now = datetime(2024, 1, 4, 12, 0, tzinfo=UTC)

    first = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    assert first.fired is False

    second = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    assert second.skip_reason == "same_bar"


def test_stale_data_skips_and_alerts_once(tmp_path):
    config = _config(tmp_path)
    conn = dbmod.init_db(config.db_path)
    instruments = {"SAF_PA": equity("SAF_PA")}
    bars = {"SAF_PA": make_bars("SAF_PA", [300.0], start="2024-01-01")}
    ctx = EvaluationContext(instruments, bars)
    strategy = _strategy("close('SAF_PA') <= 306")
    now = datetime(2024, 1, 10, 12, 0, tzinfo=UTC)

    outcome = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    assert outcome.skip_reason == "stale"

    count = conn.execute("SELECT COUNT(*) FROM alerts WHERE kind = 'DATA_STALE'").fetchone()[0]
    assert count == 1

    evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    count_again = conn.execute("SELECT COUNT(*) FROM alerts WHERE kind = 'DATA_STALE'").fetchone()[
        0
    ]
    assert count_again == 1


def test_cooldown_rearms_when_repeat(tmp_path):
    config = _config(tmp_path)
    conn = dbmod.init_db(config.db_path)
    instruments = {"SAF_PA": equity("SAF_PA")}
    bars_df = make_bars("SAF_PA", [300.0], start="2024-01-04")
    bars = {"SAF_PA": bars_df}
    ctx = EvaluationContext(instruments, bars)
    strategy = _strategy("close('SAF_PA') <= 306", repeat=True, cooldown="1d")
    now = pd_timestamp_plus_hours(bars_df["ts"].iloc[-1], 1)

    fired = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now)
    assert fired.fired is True

    bars_df = make_bars("SAF_PA", [300.0, 299.0], start="2024-01-05")
    ctx = EvaluationContext(instruments, {"SAF_PA": bars_df})
    now2 = pd_timestamp_plus_hours(bars_df["ts"].iloc[-1], 1)
    rearmed = evaluate_condition(conn, strategy, strategy.conditions[0], ctx, config, now=now2)
    state = dbmod.get_condition_state(conn, strategy.id, "entry")
    assert state["status"] in {ConditionStatus.ARMED.value, ConditionStatus.COOLDOWN.value}
    assert rearmed.skip_reason != "done"


def test_freshness_gate_detects_stale_instrument(tmp_path):
    config = _config(tmp_path)
    instruments = {"SAF_PA": equity("SAF_PA")}
    bars = {"SAF_PA": make_bars("SAF_PA", [300.0], start="2024-01-01")}
    condition = _strategy("close('SAF_PA') <= 1").conditions[0]
    now = datetime(2024, 1, 10, tzinfo=UTC)
    stale = stale_instruments({"SAF_PA"}, bars, condition, instruments, config, now=now)
    assert stale == ["SAF_PA"]

    conn = dbmod.init_db(config.db_path)
    first = record_data_stale_alert(conn, "SAF_PA", now=now)
    second = record_data_stale_alert(conn, "SAF_PA", now=now)
    assert first is not None
    assert second is None
