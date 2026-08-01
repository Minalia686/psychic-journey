-- Macro & positioning series metadata (M8).

CREATE TABLE IF NOT EXISTS series_registry (
    id         TEXT PRIMARY KEY,
    body_json  TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS series_ingest_state (
    series_id TEXT NOT NULL,
    source    TEXT NOT NULL,
    last_ts   TEXT,
    PRIMARY KEY (series_id, source)
);
