"""Parquet bar store: read/write, idempotent upsert and freshness helpers."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from engine.models import Resolution

_BAR_COLUMNS = ("ts", "open", "high", "low", "close", "volume", "source")
_PARQUET_SCHEMA = {
    "ts": "datetime64[ns, UTC]",
    "open": "float64",
    "high": "float64",
    "low": "float64",
    "close": "float64",
    "volume": "float64",
    "source": "string",
}


def parquet_path(bars_dir: Path, instrument_id: str, resolution: Resolution) -> Path:
    return bars_dir / instrument_id / f"{resolution.value}.parquet"


def read_bars(path: Path) -> pd.DataFrame:
    """Load bars from parquet; return an empty frame when the file is missing."""
    if not path.exists():
        return _empty_frame()
    df = pd.read_parquet(path)
    if "ts" in df.columns:
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
    return _coerce_schema(df)


def write_bars(path: Path, df: pd.DataFrame) -> None:
    """Atomically write bars to parquet (temp file + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = _coerce_schema(df)
    fd, tmp_name = tempfile.mkstemp(suffix=".parquet", dir=path.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        out.to_parquet(tmp_path, index=False)
        tmp_path.replace(path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def upsert_bars(path: Path, new_rows: pd.DataFrame) -> pd.DataFrame:
    """Merge ``new_rows`` into the on-disk parquet file (keep last on duplicate ts)."""
    existing = read_bars(path)
    if new_rows.empty:
        return existing
    incoming = _prepare_store_frame(new_rows)
    if existing.empty:
        merged = incoming
    else:
        merged = pd.concat([existing, incoming], ignore_index=True)
        merged = merged.drop_duplicates(subset=["ts"], keep="last")
    merged = merged.sort_values("ts").reset_index(drop=True)
    write_bars(path, merged)
    return merged


def newest_bar_ts(df: pd.DataFrame) -> datetime | None:
    if df.empty:
        return None
    ts = pd.to_datetime(df["ts"].max(), utc=True)
    return ts.to_pydatetime()


def bar_age_hours(df: pd.DataFrame, *, now: datetime | None = None) -> float | None:
    """Return the age of the newest bar in hours, or None when empty."""
    newest = newest_bar_ts(df)
    if newest is None:
        return None
    ref = now or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    else:
        ref = ref.astimezone(UTC)
    return (ref - newest).total_seconds() / 3600.0


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=list(_BAR_COLUMNS))


def _prepare_store_frame(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return _empty_frame()
    out = df.copy()
    if "source" not in out.columns:
        source = out.attrs.get("source", "unknown")
        out["source"] = str(source)
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    return _coerce_schema(out)


def _coerce_schema(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return _empty_frame()
    out = df.copy()
    for col in _BAR_COLUMNS:
        if col not in out.columns:
            if col == "source":
                out[col] = "unknown"
            elif col == "volume":
                out[col] = float("nan")
            else:
                raise ValueError(f"missing required bar column: {col}")
    out = out.loc[:, list(_BAR_COLUMNS)]
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    out["source"] = out["source"].astype("string")
    return out.sort_values("ts").reset_index(drop=True)
