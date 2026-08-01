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


def get_condition_state(
    conn: sqlite3.Connection,
    strategy_id: str,
    condition_id: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT status, last_fired_at, cooldown_until, last_eval_bar_ts
        FROM condition_state
        WHERE strategy_id = ? AND condition_id = ?
        """,
        (strategy_id, condition_id),
    ).fetchone()


def upsert_condition_state(
    conn: sqlite3.Connection,
    strategy_id: str,
    condition_id: str,
    *,
    status: str,
    last_fired_at: datetime | None,
    cooldown_until: datetime | None,
    last_eval_bar_ts: datetime | None,
) -> None:
    conn.execute(
        """
        INSERT INTO condition_state (
            strategy_id, condition_id, status,
            last_fired_at, cooldown_until, last_eval_bar_ts
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(strategy_id, condition_id) DO UPDATE SET
            status = excluded.status,
            last_fired_at = excluded.last_fired_at,
            cooldown_until = excluded.cooldown_until,
            last_eval_bar_ts = excluded.last_eval_bar_ts
        """,
        (
            strategy_id,
            condition_id,
            status,
            _iso(last_fired_at),
            _iso(cooldown_until),
            _iso(last_eval_bar_ts),
        ),
    )
    conn.commit()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    else:
        value = value.astimezone(UTC)
    return value.isoformat()


def get_alert(conn: sqlite3.Connection, alert_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()


def list_undelivered_alert_ids(conn: sqlite3.Connection) -> list[int]:
    rows = conn.execute(
        "SELECT id FROM alerts WHERE delivered = 0 ORDER BY id"
    ).fetchall()
    return [int(r["id"]) for r in rows]


def mark_alert_delivered(conn: sqlite3.Connection, alert_id: int) -> None:
    conn.execute("UPDATE alerts SET delivered = 1 WHERE id = ?", (alert_id,))
    conn.commit()


def list_catalysts(conn: sqlite3.Connection, strategy_id: str | None = None) -> list[sqlite3.Row]:
    if strategy_id is None:
        rows = conn.execute(
            "SELECT * FROM catalysts ORDER BY strategy_id, date"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM catalysts WHERE strategy_id = ? ORDER BY date",
            (strategy_id,),
        ).fetchall()
    return list(rows)


def get_catalyst_by_strategy_date(
    conn: sqlite3.Connection,
    strategy_id: str,
    date: str,
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM catalysts WHERE strategy_id = ? AND date = ?",
        (strategy_id, date),
    ).fetchone()


def upsert_catalyst(
    conn: sqlite3.Connection,
    *,
    strategy_id: str,
    date: str,
    event: str,
    review: str,
) -> int:
    existing = get_catalyst_by_strategy_date(conn, strategy_id, date)
    if existing is not None:
        return int(existing["id"])
    cur = conn.execute(
        """
        INSERT INTO catalysts (strategy_id, date, event, review, warned_at, reviewed_at)
        VALUES (?, ?, ?, ?, NULL, NULL)
        """,
        (strategy_id, date, event, review),
    )
    conn.commit()
    return int(cur.lastrowid)


def mark_catalyst_warned(conn: sqlite3.Connection, catalyst_id: int, warned_at: datetime) -> None:
    conn.execute(
        "UPDATE catalysts SET warned_at = ? WHERE id = ?",
        (_iso(warned_at), catalyst_id),
    )
    conn.commit()


def mark_catalyst_reviewed(
    conn: sqlite3.Connection,
    catalyst_id: int,
    reviewed_at: datetime,
) -> None:
    conn.execute(
        "UPDATE catalysts SET reviewed_at = ? WHERE id = ?",
        (_iso(reviewed_at), catalyst_id),
    )
    conn.commit()


def insert_review(
    conn: sqlite3.Connection,
    *,
    strategy_id: str,
    premise_id: str,
    verdict: str,
    note: str | None = None,
    ts: datetime | None = None,
) -> int:
    when = ts or datetime.now(UTC)
    cur = conn.execute(
        """
        INSERT INTO reviews (ts, strategy_id, premise_id, verdict, note)
        VALUES (?, ?, ?, ?, ?)
        """,
        (_iso(when), strategy_id, premise_id, verdict, note),
    )
    conn.commit()
    return int(cur.lastrowid)


def list_reviews(conn: sqlite3.Connection, strategy_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM reviews WHERE strategy_id = ? ORDER BY ts DESC, id DESC",
        (strategy_id,),
    ).fetchall()
    return list(rows)


def latest_review_verdicts(conn: sqlite3.Connection, strategy_id: str) -> dict[str, str]:
    """Return the most recent verdict per premise for a strategy."""
    rows = list_reviews(conn, strategy_id)
    verdicts: dict[str, str] = {}
    for row in rows:
        premise_id = row["premise_id"]
        if premise_id not in verdicts:
            verdicts[premise_id] = row["verdict"]
    return verdicts


def last_review_ts(conn: sqlite3.Connection, strategy_id: str) -> datetime | None:
    row = conn.execute(
        "SELECT ts FROM reviews WHERE strategy_id = ? ORDER BY ts DESC LIMIT 1",
        (strategy_id,),
    ).fetchone()
    if row is None:
        return None
    return _parse_dt(row["ts"])


def _parse_dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def get_series_ingest_last_ts(
    conn: sqlite3.Connection,
    series_id: str,
    source: str,
) -> str | None:
    row = conn.execute(
        """
        SELECT last_ts FROM series_ingest_state
        WHERE series_id = ? AND source = ?
        """,
        (series_id, source),
    ).fetchone()
    if row is None:
        return None
    return row["last_ts"]


def set_series_ingest_last_ts(
    conn: sqlite3.Connection,
    series_id: str,
    source: str,
    last_ts: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO series_ingest_state (series_id, source, last_ts)
        VALUES (?, ?, ?)
        ON CONFLICT(series_id, source)
        DO UPDATE SET last_ts = excluded.last_ts
        """,
        (series_id, source, _iso(last_ts)),
    )
    conn.commit()


def upsert_series_row(conn: sqlite3.Connection, series_id: str, body_json: str) -> None:
    conn.execute(
        """
        INSERT INTO series_registry (id, body_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            body_json = excluded.body_json,
            updated_at = excluded.updated_at
        """,
        (series_id, body_json, _utcnow()),
    )
    conn.commit()
