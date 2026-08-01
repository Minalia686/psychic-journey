from __future__ import annotations

from pathlib import Path

from engine.store import db as dbmod

_EXPECTED_TABLES = {
    "instruments",
    "ingest_state",
    "strategy_state",
    "condition_state",
    "catalysts",
    "alerts",
    "reviews",
    "ledger",
    "series_registry",
    "series_ingest_state",
}


def _table_names(conn) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r["name"] for r in rows}


def test_init_db_creates_all_tables(tmp_path: Path):
    conn = dbmod.init_db(tmp_path / "engine.db")
    try:
        assert _EXPECTED_TABLES.issubset(_table_names(conn))
    finally:
        conn.close()


def test_migrations_are_idempotent(tmp_path: Path):
    db_path = tmp_path / "engine.db"
    conn = dbmod.connect(db_path)
    try:
        first = dbmod.apply_migrations(conn)
        assert "0001_init.sql" in first
        assert "0002_series.sql" in dbmod.applied_migrations(conn)
        # Applying again is a no-op.
        second = dbmod.apply_migrations(conn)
        assert second == []
        assert "0001_init.sql" in dbmod.applied_migrations(conn)
    finally:
        conn.close()


def test_wal_mode_enabled(tmp_path: Path):
    conn = dbmod.connect(tmp_path / "engine.db")
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
    finally:
        conn.close()
