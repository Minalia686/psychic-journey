"""Ingestion orchestration: source fallback, incremental fetch and backfill."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from engine.config import EngineConfig
from engine.models import Instrument, Resolution, SourceMapping
from engine.registry import Registry, load_instruments
from engine.sources import SourceError, get_source
from engine.store import bars as barsmod
from engine.store import db as dbmod

_DEFAULT_BACKFILL_START = datetime(2015, 1, 1, tzinfo=UTC)


@dataclass
class IngestResult:
    instrument_id: str
    resolution: Resolution
    source: str | None
    rows_fetched: int
    rows_stored: int
    ok: bool
    error: str | None = None


def sync_instruments(conn, instruments: dict[str, Instrument]) -> None:
    for inst in instruments.values():
        dbmod.upsert_instrument_row(conn, inst.id, inst.model_dump_json())


def ingest_instrument(
    conn,
    instrument: Instrument,
    *,
    raw_bars_dir: Path,
    resolution: Resolution = Resolution.D1,
    start: datetime | None = None,
    end: datetime | None = None,
    fixture_root: Path | None = None,
    rate_limit_rpm: int = 30,
    overlap_bars: int = 5,
) -> IngestResult:
    """Fetch bars for one instrument with source fallback and upsert to parquet."""
    end_utc = _as_utc(end or datetime.now(UTC))
    mappings = sorted(instrument.sources, key=lambda m: m.priority)
    last_error: str | None = None

    for mapping in mappings:
        try:
            fetch_start = _resolve_start(
                conn,
                instrument.id,
                resolution,
                mapping,
                explicit_start=start,
                overlap_bars=overlap_bars,
            )
            source = get_source(
                mapping.source,
                fixture_root=fixture_root,
                rate_limit_rpm=rate_limit_rpm,
            )
            df = source.fetch_bars(mapping, resolution, fetch_start, end_utc)
            if not df.attrs.get("complete", False):
                raise SourceError(f"{mapping.source}: incomplete data for {mapping.symbol!r}")

            if df.empty:
                dbmod.set_ingest_last_ts(
                    conn,
                    instrument.id,
                    resolution.value,
                    mapping.source,
                    fetch_start,
                )
                return IngestResult(
                    instrument_id=instrument.id,
                    resolution=resolution,
                    source=mapping.source,
                    rows_fetched=0,
                    rows_stored=0,
                    ok=True,
                )

            store_df = _attach_source(df, mapping.source)
            path = barsmod.parquet_path(raw_bars_dir, instrument.id, resolution)
            before = barsmod.read_bars(path)
            merged = barsmod.upsert_bars(path, store_df)
            rows_added = len(merged) - len(before)

            newest = barsmod.newest_bar_ts(merged)
            if newest is not None:
                dbmod.set_ingest_last_ts(
                    conn,
                    instrument.id,
                    resolution.value,
                    mapping.source,
                    newest,
                )

            return IngestResult(
                instrument_id=instrument.id,
                resolution=resolution,
                source=mapping.source,
                rows_fetched=len(df),
                rows_stored=rows_added,
                ok=True,
            )
        except SourceError as exc:
            last_error = str(exc)
            continue

    return IngestResult(
        instrument_id=instrument.id,
        resolution=resolution,
        source=None,
        rows_fetched=0,
        rows_stored=0,
        ok=False,
        error=last_error or "all sources failed",
    )


def ingest_all(
    registry: Registry,
    config: EngineConfig,
    *,
    fixture_root: Path | None = None,
    resolutions: list[Resolution] | None = None,
) -> list[IngestResult]:
    conn = dbmod.init_db(config.db_path)
    try:
        sync_instruments(conn, registry.instruments)
        res_list = resolutions or _resolutions_for_registry(registry)
        results: list[IngestResult] = []
        for instrument in registry.instruments.values():
            for resolution in res_list:
                if not _instrument_supports_resolution(instrument, resolution):
                    continue
                results.append(
                    ingest_instrument(
                        conn,
                        instrument,
                        raw_bars_dir=config.raw_bars_dir,
                        resolution=resolution,
                        fixture_root=fixture_root,
                        rate_limit_rpm=config.rate_limit_rpm,
                        overlap_bars=config.overlap_bars,
                    )
                )
        return results
    finally:
        conn.close()


def backfill_instrument(
    instrument: Instrument,
    config: EngineConfig,
    *,
    start: datetime,
    fixture_root: Path | None = None,
) -> IngestResult:
    conn = dbmod.init_db(config.db_path)
    try:
        sync_instruments(conn, {instrument.id: instrument})
        return ingest_instrument(
            conn,
            instrument,
            raw_bars_dir=config.raw_bars_dir,
            start=start,
            fixture_root=fixture_root,
            rate_limit_rpm=config.rate_limit_rpm,
            overlap_bars=config.overlap_bars,
        )
    finally:
        conn.close()


def load_registry_for_ingest(config: EngineConfig) -> Registry:
    instruments, errors = load_instruments(config.instruments_path)
    if errors:
        joined = "; ".join(errors)
        raise ValueError(f"cannot ingest with invalid instruments registry: {joined}")
    return Registry(instruments=instruments)


def _resolve_start(
    conn,
    instrument_id: str,
    resolution: Resolution,
    mapping: SourceMapping,
    *,
    explicit_start: datetime | None,
    overlap_bars: int,
) -> datetime:
    if explicit_start is not None:
        return _as_utc(explicit_start)

    last_ts_raw = dbmod.get_ingest_last_ts(conn, instrument_id, resolution.value, mapping.source)
    if last_ts_raw is None:
        return _DEFAULT_BACKFILL_START

    last_ts = datetime.fromisoformat(last_ts_raw)
    if last_ts.tzinfo is None:
        last_ts = last_ts.replace(tzinfo=UTC)
    return _subtract_bars(last_ts, resolution, overlap_bars)


def _subtract_bars(ts: datetime, resolution: Resolution, bars: int) -> datetime:
    if resolution == Resolution.D1:
        return ts - timedelta(days=bars)
    if resolution == Resolution.H1:
        return ts - timedelta(hours=bars)
    raise ValueError(f"unsupported resolution: {resolution}")


def _attach_source(df: pd.DataFrame, source_name: str) -> pd.DataFrame:
    out = df.copy()
    out["source"] = source_name
    return out


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _resolutions_for_registry(registry: Registry) -> list[Resolution]:
    resolutions = {Resolution.D1}
    for instrument in registry.instruments.values():
        if any(m.source.startswith("ccxt:") for m in instrument.sources):
            resolutions.add(Resolution.H1)
    return sorted(resolutions, key=lambda r: r.value)


def _instrument_supports_resolution(instrument: Instrument, resolution: Resolution) -> bool:
    if resolution == Resolution.D1:
        if all(m.source.startswith("ccxt:") for m in instrument.sources):
            return False
        return True
    return any(m.source.startswith("ccxt:") for m in instrument.sources)
