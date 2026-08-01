"""Series ingestion orchestration (M8)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from engine.config import EngineConfig
from engine.models import SeriesSourceMapping, SeriesSpec
from engine.registry import Registry
from engine.sources.series_base import SeriesError, get_series_source
from engine.store import db as dbmod
from engine.store import series as seriesmod

_DEFAULT_BACKFILL_START = datetime(2015, 1, 1, tzinfo=UTC)
_OVERLAP_POINTS = 2


@dataclass
class SeriesIngestResult:
    series_id: str
    source: str | None
    rows_fetched: int
    rows_stored: int
    ok: bool
    error: str | None = None


def sync_series_registry(conn, series: dict[str, SeriesSpec]) -> None:
    for spec in series.values():
        dbmod.upsert_series_row(conn, spec.id, spec.model_dump_json())


def ingest_series(
    conn,
    spec: SeriesSpec,
    *,
    series_dir: Path,
    start: datetime | None = None,
    end: datetime | None = None,
    fixture_root: Path | None = None,
    rate_limit_rpm: int = 30,
) -> SeriesIngestResult:
    end_utc = _as_utc(end or datetime.now(UTC))
    mappings = sorted(spec.sources, key=lambda m: m.priority)
    last_error: str | None = None

    for mapping in mappings:
        try:
            fetch_start = _resolve_start(conn, spec.id, mapping, explicit_start=start)
            source = get_series_source(
                mapping.source,
                fixture_root=fixture_root,
                rate_limit_rpm=rate_limit_rpm,
            )
            df = source.fetch_series(mapping, fetch_start, end_utc)
            if not df.attrs.get("complete", False):
                raise SeriesError(f"{mapping.source}: incomplete data for {mapping.symbol!r}")

            if df.empty:
                return SeriesIngestResult(
                    series_id=spec.id,
                    source=mapping.source,
                    rows_fetched=0,
                    rows_stored=0,
                    ok=True,
                )

            store_df = df.copy()
            store_df["source"] = mapping.source
            path = seriesmod.parquet_path(series_dir, spec.id)
            before = seriesmod.read_series(path)
            merged = seriesmod.upsert_series(path, store_df)
            rows_added = len(merged) - len(before)

            newest = seriesmod.newest_ts(merged)
            if newest is not None:
                dbmod.set_series_ingest_last_ts(conn, spec.id, mapping.source, newest)

            return SeriesIngestResult(
                series_id=spec.id,
                source=mapping.source,
                rows_fetched=len(df),
                rows_stored=rows_added,
                ok=True,
            )
        except SeriesError as exc:
            last_error = str(exc)
            continue

    return SeriesIngestResult(
        series_id=spec.id,
        source=None,
        rows_fetched=0,
        rows_stored=0,
        ok=False,
        error=last_error or "all sources failed",
    )


def ingest_all_series(
    registry: Registry,
    config: EngineConfig,
    *,
    fixture_root: Path | None = None,
) -> list[SeriesIngestResult]:
    if not registry.series:
        return []
    conn = dbmod.init_db(config.db_path)
    try:
        sync_series_registry(conn, registry.series)
        return [
            ingest_series(
                conn,
                spec,
                series_dir=config.series_dir,
                fixture_root=fixture_root,
                rate_limit_rpm=config.rate_limit_rpm,
            )
            for spec in registry.series.values()
        ]
    finally:
        conn.close()


def load_series_data(registry: Registry, series_dir: Path) -> dict[str, pd.DataFrame]:
    loaded: dict[str, pd.DataFrame] = {}
    for series_id in registry.series:
        path = seriesmod.parquet_path(series_dir, series_id)
        loaded[series_id] = seriesmod.read_series(path)
    return loaded


def _resolve_start(
    conn,
    series_id: str,
    mapping: SeriesSourceMapping,
    *,
    explicit_start: datetime | None,
) -> datetime:
    if explicit_start is not None:
        return _as_utc(explicit_start)
    last_ts_raw = dbmod.get_series_ingest_last_ts(conn, series_id, mapping.source)
    if last_ts_raw is None:
        return _DEFAULT_BACKFILL_START
    last_ts = datetime.fromisoformat(last_ts_raw)
    if last_ts.tzinfo is None:
        last_ts = last_ts.replace(tzinfo=UTC)
    return last_ts - timedelta(days=7 * _OVERLAP_POINTS)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
