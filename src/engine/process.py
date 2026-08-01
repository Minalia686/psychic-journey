"""Processing orchestration: canonicalize raw bars into the canonical store."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from engine.config import CalendarConfig, EngineConfig
from engine.ingest import load_registry_for_ingest
from engine.models import Instrument, Resolution
from engine.processing.canonical import canonicalize
from engine.registry import Registry
from engine.store import bars as barsmod

_DEFAULT_CALENDAR = CalendarConfig(
    timezone="UTC",
    weekmask="Mon Tue Wed Thu Fri",
    session_close=None,
)


@dataclass
class ProcessResult:
    instrument_id: str
    resolution: Resolution
    rows_in: int
    rows_out: int
    stale: bool
    scale_suspect: bool
    gap_count: int
    ok: bool


def process_instrument(
    instrument: Instrument,
    config: EngineConfig,
    *,
    resolution: Resolution = Resolution.D1,
    now: datetime | None = None,
) -> ProcessResult:
    """Canonicalize one instrument's raw bars into the canonical parquet store."""
    raw_path = barsmod.parquet_path(config.raw_bars_dir, instrument.id, resolution)
    canonical_path = barsmod.parquet_path(config.bars_dir, instrument.id, resolution)

    raw = barsmod.read_bars(raw_path)
    canonical_prev = barsmod.read_bars(canonical_path)
    calendar = config.calendars.get(instrument.calendar, _DEFAULT_CALENDAR)

    previous_raw = None
    scale_check_df = None
    if not canonical_prev.empty:
        last_ts = canonical_prev["ts"].max()
        previous_raw = raw[raw["ts"] <= last_ts]
        new_raw = raw[raw["ts"] > last_ts]
        if not new_raw.empty:
            scale_check_df = new_raw

    result = canonicalize(
        raw,
        instrument,
        calendar,
        resolution=resolution,
        daily_grace_hours=config.daily_grace_hours,
        now=now,
        previous_bars=previous_raw,
        scale_check_df=scale_check_df,
    )

    if result.scale_suspect:
        return ProcessResult(
            instrument_id=instrument.id,
            resolution=resolution,
            rows_in=len(raw),
            rows_out=len(canonical_prev),
            stale=result.stale,
            scale_suspect=True,
            gap_count=int(result.gap.sum()) if not result.gap.empty else 0,
            ok=False,
        )

    barsmod.write_bars(canonical_path, result.bars)
    return ProcessResult(
        instrument_id=instrument.id,
        resolution=resolution,
        rows_in=len(raw),
        rows_out=len(result.bars),
        stale=result.stale,
        scale_suspect=False,
        gap_count=int(result.gap.sum()) if not result.gap.empty else 0,
        ok=True,
    )


def process_all(
    registry: Registry,
    config: EngineConfig,
    *,
    now: datetime | None = None,
) -> list[ProcessResult]:
    return [process_instrument(inst, config, now=now) for inst in registry.instruments.values()]


def load_registry_for_process(config: EngineConfig) -> Registry:
    return load_registry_for_ingest(config)
