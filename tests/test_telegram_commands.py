from __future__ import annotations

from datetime import UTC, datetime

from engine.notify.telegram import handle_ack, handle_override
from engine.store import db as dbmod


def _insert_alert(conn) -> int:
    cur = conn.execute(
        """
        INSERT INTO alerts (ts, strategy_id, condition_id, kind, payload_json, delivered)
        VALUES (?, 'test-only', 'entry_t1', 'BUY', '{}', 0)
        """,
        (datetime.now(UTC).isoformat(),),
    )
    conn.commit()
    return int(cur.lastrowid)


def test_ack_and_override_write_ledger(tmp_path):
    conn = dbmod.init_db(tmp_path / "engine.db")
    alert_id = _insert_alert(conn)

    ack_msg = handle_ack(conn, alert_id, actor="tester")
    assert "acknowledged" in ack_msg
    rows = conn.execute("SELECT kind FROM ledger WHERE ref_alert_id = ?", (alert_id,)).fetchall()
    assert any(r["kind"] == "ack" for r in rows)

    override_msg = handle_override(conn, alert_id, "thesis changed", actor="tester")
    assert "override recorded" in override_msg
    rows = conn.execute(
        "SELECT kind, body_json FROM ledger WHERE ref_alert_id = ?", (alert_id,)
    ).fetchall()
    assert any(r["kind"] == "override" for r in rows)

    missing = handle_override(conn, 9999, "nope")
    assert "not found" in missing

    no_reason = handle_override(conn, alert_id, "  ")
    assert "requires a reason" in no_reason
