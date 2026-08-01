"""Parquet store for macro/positioning series (M8)."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

_SERIES_COLUMNS = ("ts", "value", "source")
_PARQUET_SCHEMA = {
    "ts": "datetime64[ns, UTC]",
    "value": "float64",
    "source": "string",
}


def parquet_path(series_dir: Path, series_id: str) -> Path:
    return series_dir / f"{series_id}.parquet"


def read_series(path: Path) -> pd.DataFrame:
    if not path.exists():
        return _empty_frame()
    df = pd.read_parquet(path)
    if "ts" in df.columns:
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
    return _coerce_schema(df)


def write_series(path: Path, df: pd.DataFrame) -> None:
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


def upsert_series(path: Path, new_rows: pd.DataFrame) -> pd.DataFrame:
    existing = read_series(path)
    if new_rows.empty:
        return existing
    incoming = _prepare_store_frame(new_rows)
    if existing.empty:
        merged = incoming
    else:
        merged = pd.concat([existing, incoming], ignore_index=True)
        merged = merged.drop_duplicates(subset=["ts"], keep="last")
    merged = merged.sort_values("ts").reset_index(drop=True)
    write_series(path, merged)
    return merged


def newest_ts(df: pd.DataFrame) -> datetime | None:
    if df.empty:
        return None
    return pd.to_datetime(df["ts"].max(), utc=True).to_pydatetime()


def age_hours(df: pd.DataFrame, *, now: datetime | None = None) -> float | None:
    newest = newest_ts(df)
    if newest is None:
        return None
    ref = now or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    else:
        ref = ref.astimezone(UTC)
    return (ref - newest).total_seconds() / 3600.0


def percentile_rank(values: pd.Series, current: float) -> float:
    """Return the fraction of ``values`` less than or equal to ``current``."""
    clean = values.dropna()
    if clean.empty:
        return float("nan")
    return float((clean <= current).sum() / len(clean))


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=list(_SERIES_COLUMNS))


def _prepare_store_frame(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return _empty_frame()
    out = df.copy()
    if "source" not in out.columns:
        out["source"] = str(out.attrs.get("source", "unknown"))
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    return _coerce_schema(out)


def _coerce_schema(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return _empty_frame()
    out = df.copy()
    for col in _SERIES_COLUMNS:
        if col not in out.columns:
            if col == "source":
                out[col] = "unknown"
            else:
                raise ValueError(f"missing required series column: {col}")
    out = out.loc[:, list(_SERIES_COLUMNS)]
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    out["value"] = pd.to_numeric(out["value"], errors="coerce").astype("float64")
    out["source"] = out["source"].astype("string")
    return out.sort_values("ts").reset_index(drop=True)
