"""Processing orchestration: canonicalize raw bars into the canonical store."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from engine.config import CalendarConfig, EngineConfig
from engine.ingest import load_registry_for_ingest
from engine.models import Instrument, Resolution
from engine.processing.canonical import canonicalize
from engine.processing.continuous import build_continuous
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

    raw = _load_raw_bars(instrument, config, resolution)
    if raw.empty and raw_path.exists():
        raw = barsmod.read_bars(raw_path)

    canonical_prev = barsmod.read_bars(canonical_path)
    calendar = config.calendars.get(instrument.calendar, _DEFAULT_CALENDAR)

    previous_raw = None
    scale_check_df = None
    if not canonical_prev.empty and not raw.empty:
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
    resolutions: list[Resolution] | None = None,
) -> list[ProcessResult]:
    res_list = resolutions or _resolutions_to_process(registry, config)
    results: list[ProcessResult] = []
    for instrument in registry.instruments.values():
        for resolution in res_list:
            raw_path = barsmod.parquet_path(config.raw_bars_dir, instrument.id, resolution)
            if _should_process(instrument, config, resolution, raw_path):
                results.append(
                    process_instrument(instrument, config, resolution=resolution, now=now)
                )
    return results


def load_registry_for_process(config: EngineConfig) -> Registry:
    return load_registry_for_ingest(config)


def _load_raw_bars(
    instrument: Instrument,
    config: EngineConfig,
    resolution: Resolution,
) -> pd.DataFrame:
    cont = config.continuous.get(instrument.id)
    if cont is not None and resolution == Resolution.D1:
        built = _build_continuous_raw(instrument, config, cont)
        if built is not None:
            return built
    path = barsmod.parquet_path(config.raw_bars_dir, instrument.id, resolution)
    return barsmod.read_bars(path)


def _build_continuous_raw(
    instrument: Instrument,
    config: EngineConfig,
    cont,
) -> pd.DataFrame | None:
    contracts_dir = config.contracts_dir or (config.raw_bars_dir / "contracts")
    contract_bars: dict[str, pd.DataFrame] = {}
    for contract in cont.contracts:
        path = barsmod.parquet_path(contracts_dir, contract, Resolution.D1)
        csv_path = contracts_dir / contract / f"{Resolution.D1.value}.csv"
        if path.exists():
            df = barsmod.read_bars(path)
        elif csv_path.exists():
            df = pd.read_csv(csv_path, parse_dates=["ts"])
            if df["ts"].dt.tz is None:
                df["ts"] = df["ts"].dt.tz_localize("UTC")
        else:
            return None
        contract_bars[contract] = df
    method = cont.adjust_method if cont.adjust_method in {"ratio", "panama"} else "ratio"
    return build_continuous(
        list(cont.contracts),
        cont.roll_rule,
        method,  # type: ignore[arg-type]
        contract_bars=contract_bars,
    )


def _resolutions_to_process(registry: Registry, config: EngineConfig) -> list[Resolution]:
    resolutions = {Resolution.D1}
    for instrument in registry.instruments.values():
        if any(m.source.startswith("ccxt:") for m in instrument.sources):
            resolutions.add(Resolution.H1)
    if config.continuous:
        resolutions.add(Resolution.D1)
    return sorted(resolutions, key=lambda r: r.value)


def _should_process(
    instrument: Instrument,
    config: EngineConfig,
    resolution: Resolution,
    raw_path: Path,
) -> bool:
    if config.continuous.get(instrument.id) and resolution == Resolution.D1:
        return True
    if raw_path.exists():
        return True
    is_ccxt = any(m.source.startswith("ccxt:") for m in instrument.sources)
    return is_ccxt and resolution == Resolution.H1
