"""SQLite connection, schema migrations and low-level accessors.

Migrations are ordered ``.sql`` files in ``migrations/`` applied at startup and
tracked in a ``schema_migrations`` table so startup is idempotent.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection in WAL mode with foreign keys enforced."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )
    conn.commit()


def applied_migrations(conn: sqlite3.Connection) -> set[str]:
    _ensure_migrations_table(conn)
    rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    return {row["version"] for row in rows}


def _migration_files(migrations_dir: Path) -> list[Path]:
    return sorted(migrations_dir.glob("*.sql"))


def apply_migrations(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> list[str]:
    """Apply any not-yet-applied migrations in filename order.

    Returns the list of migration versions applied by this call (empty if the
    database was already up to date).
    """
    migrations_dir = migrations_dir or _MIGRATIONS_DIR
    done = applied_migrations(conn)
    newly_applied: list[str] = []
    for path in _migration_files(migrations_dir):
        version = path.name
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, _utcnow()),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        newly_applied.append(version)
    return newly_applied


def init_db(db_path: str | Path) -> sqlite3.Connection:
    """Open the database and bring its schema fully up to date."""
    conn = connect(db_path)
    apply_migrations(conn)
    return conn


def get_ingest_last_ts(
    conn: sqlite3.Connection,
    instrument_id: str,
    resolution: str,
    source: str,
) -> str | None:
    row = conn.execute(
        """
        SELECT last_ts FROM ingest_state
        WHERE instrument_id = ? AND resolution = ? AND source = ?
        """,
        (instrument_id, resolution, source),
    ).fetchone()
    if row is None:
        return None
    return row["last_ts"]


def set_ingest_last_ts(
    conn: sqlite3.Connection,
    instrument_id: str,
    resolution: str,
    source: str,
    last_ts: datetime,
) -> None:
    if last_ts.tzinfo is None:
        last_ts = last_ts.replace(tzinfo=UTC)
    else:
        last_ts = last_ts.astimezone(UTC)
    conn.execute(
        """
        INSERT INTO ingest_state (instrument_id, resolution, source, last_ts)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(instrument_id, resolution, source)
        DO UPDATE SET last_ts = excluded.last_ts
        """,
        (instrument_id, resolution, source, last_ts.isoformat()),
    )
    conn.commit()


def upsert_instrument_row(
    conn: sqlite3.Connection,
    instrument_id: str,
    body_json: str,
) -> None:
    conn.execute(
        """
        INSERT INTO instruments (id, body_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            body_json = excluded.body_json,
            updated_at = excluded.updated_at
        """,
        (instrument_id, body_json, _utcnow()),
    )
    conn.commit()
