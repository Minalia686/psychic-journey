from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from engine.catalysts import run_catalyst_check, sync_catalysts
from engine.config import EngineConfig
from engine.notify.telegram import handle_review
from engine.registry import load_and_validate
from engine.reviews import review_kill_rule, submit_review_walk
from engine.scheduler import run_catalyst_check_once
from engine.store import db as dbmod

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


@dataclass
class CaptureSender:
    messages: list[str] = field(default_factory=list)

    def send(self, text: str) -> bool:
        self.messages.append(text)
        return True


def _config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        data_dir=tmp_path / "data",
        raw_bars_dir=tmp_path / "data" / "raw_bars",
        bars_dir=tmp_path / "data" / "bars",
        db_path=tmp_path / "data" / "engine.db",
        instruments_path=FIXTURES / "instruments.yaml",
        strategies_dir=FIXTURES / "strategies",
        series_path=FIXTURES / "series.yaml",
        rate_limit_rpm=1000,
    )


def _load_registry(config: EngineConfig):
    result = load_and_validate(
        config.instruments_path,
        config.strategies_dir,
        FIXTURES / "series.yaml",
    )
    assert result.ok, result.errors
    return result.registry


def test_review_kill_rule():
    assert review_kill_rule(["intact", "intact"]) is False
    assert review_kill_rule(["shaky", "shaky"]) is True
    assert review_kill_rule(["falsified"]) is True
    assert review_kill_rule(["intact", "shaky", "intact"]) is False


def test_catalyst_warn_review_kill_flow(tmp_path):
    """Fixture catalyst drives T-3 warn → T+1 review prompt → review-KILL."""
    config = _config(tmp_path)
    registry = _load_registry(config)
    strategy = registry.strategies["test-only"]
    conn = dbmod.init_db(config.db_path)
    sender = CaptureSender()

    sync_catalysts(conn, registry)
    rows = dbmod.list_catalysts(conn, "test-only")
    assert len(rows) == 1
    assert rows[0]["date"] == "2026-09-01"

    t_minus_3 = datetime(2026, 8, 29, 8, 0, tzinfo=UTC)
    warn_result = run_catalyst_check(conn, registry, config, sender, now=t_minus_3)
    assert warn_result.warnings_sent == 1
    assert any("[CATALYST]" in m for m in sender.messages)
    assert rows[0]["id"] == dbmod.list_catalysts(conn, "test-only")[0]["id"]
    updated = dbmod.list_catalysts(conn, "test-only")[0]
    assert updated["warned_at"] is not None

    sender.messages.clear()
    t_plus_1 = datetime(2026, 9, 2, 8, 0, tzinfo=UTC)
    prompt_result = run_catalyst_check(conn, registry, config, sender, now=t_plus_1)
    assert prompt_result.review_prompts_sent == 1
    assert any("[REVIEW]" in m for m in sender.messages)

    kill_result = submit_review_walk(
        conn,
        strategy,
        {"copper_demand": "falsified"},
        now=t_plus_1,
    )
    assert kill_result.kill_triggered is True
    assert kill_result.alert_id is not None

    alert = dbmod.get_alert(conn, kill_result.alert_id)
    assert alert is not None
    assert alert["kind"] == "KILL"
    assert alert["strategy_id"] == "test-only"

    reviewed = dbmod.list_catalysts(conn, "test-only")[0]
    assert reviewed["reviewed_at"] is not None

    ledger_kinds = {
        r["kind"]
        for r in conn.execute(
            "SELECT kind FROM ledger WHERE strategy_id = ?", ("test-only",)
        ).fetchall()
    }
    assert "review_completed" in ledger_kinds
    assert "review_kill" in ledger_kinds


def test_handle_review_via_telegram_helper(tmp_path):
    config = _config(tmp_path)
    registry = _load_registry(config)
    strategy = registry.strategies["test-only"]
    conn = dbmod.init_db(config.db_path)

    msg = handle_review(
        conn,
        strategy,
        {"copper_demand": "intact"},
        now=datetime(2026, 9, 2, 12, 0, tzinfo=UTC),
    )
    assert "thesis intact" in msg
    assert dbmod.latest_review_verdicts(conn, "test-only") == {"copper_demand": "intact"}


def test_catalyst_check_cli_once(tmp_path):
    config = _config(tmp_path)
    result = run_catalyst_check_once(
        config,
        dry_run=True,
        now=datetime(2026, 8, 29, 8, 0, tzinfo=UTC),
    )
    assert result.warnings_sent == 1
