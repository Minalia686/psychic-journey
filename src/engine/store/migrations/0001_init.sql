-- Initial metadata + ledger schema (§5).
-- Append-only tables (alerts, ledger) are never UPDATEd/DELETEd by application code.

CREATE TABLE IF NOT EXISTS instruments (
    id         TEXT PRIMARY KEY,
    body_json  TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_state (
    instrument_id TEXT NOT NULL,
    resolution    TEXT NOT NULL,
    source        TEXT NOT NULL,
    last_ts       TEXT,
    PRIMARY KEY (instrument_id, resolution, source)
);

CREATE TABLE IF NOT EXISTS strategy_state (
    strategy_id   TEXT PRIMARY KEY,
    state         TEXT NOT NULL,
    manifest_hash TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS condition_state (
    strategy_id      TEXT NOT NULL,
    condition_id     TEXT NOT NULL,
    status           TEXT NOT NULL,           -- armed | fired | cooldown | done
    last_fired_at    TEXT,
    cooldown_until   TEXT,
    last_eval_bar_ts TEXT,
    PRIMARY KEY (strategy_id, condition_id)
);

CREATE TABLE IF NOT EXISTS catalysts (
    id          INTEGER PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    date        TEXT NOT NULL,
    event       TEXT NOT NULL,
    review      TEXT NOT NULL,
    warned_at   TEXT,
    reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id           INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    strategy_id  TEXT NOT NULL,
    condition_id TEXT,
    kind         TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    delivered    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reviews (
    id          INTEGER PRIMARY KEY,
    ts          TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    premise_id  TEXT NOT NULL,
    verdict     TEXT NOT NULL,               -- intact | shaky | falsified
    note        TEXT
);

CREATE TABLE IF NOT EXISTS ledger (
    id           INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    kind         TEXT NOT NULL,
    strategy_id  TEXT,
    ref_alert_id INTEGER,
    actor        TEXT,
    body_json    TEXT NOT NULL
);
