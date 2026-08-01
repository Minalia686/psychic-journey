"""Stooq fallback bar adapter (pandas-datareader)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from pandas_datareader import data as pdr

from engine.models import Resolution, SourceMapping
from engine.sources.base import (
    DataSource,
    SourceError,
    TokenBucket,
    normalize_bars,
    read_fixture_csv,
    register_source,
    with_retries,
)


@register_source
class StooqSource(DataSource):
    name = "stooq"

    def __init__(
        self,
        *,
        fixture_root: Path | None = None,
        rate_limit_rpm: int = 30,
    ) -> None:
        self._fixture_root = fixture_root
        self._bucket = TokenBucket(rate_limit_rpm)

    def fetch_bars(
        self,
        mapping: SourceMapping,
        resolution: Resolution,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        if self._fixture_root is not None:
            path = self._fixture_root / "stooq" / f"{mapping.symbol}.csv"
            return read_fixture_csv(path, self.name)

        if resolution != Resolution.D1:
            raise SourceError(f"{self.name}: only daily (1d) resolution is supported in v1")

        start_utc = _as_utc(start)
        end_utc = _as_utc(end)
        if start_utc >= end_utc:
            empty = pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
            empty.attrs["complete"] = True
            empty.attrs["source"] = self.name
            return empty

        def _download() -> pd.DataFrame:
            self._bucket.acquire()
            raw = pdr.DataReader(
                mapping.symbol,
                "stooq",
                start=start_utc.date(),
                end=end_utc.date(),
            )
            if raw is None or raw.empty:
                raise SourceError(f"{self.name}: no data for {mapping.symbol!r}")
            return _from_stooq(raw)

        try:
            df = with_retries(_download)
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(f"{self.name}: fetch failed for {mapping.symbol!r}: {exc}") from exc

        return normalize_bars(df, self.name, complete=True)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _from_stooq(raw: pd.DataFrame) -> pd.DataFrame:
    if isinstance(raw.index, pd.DatetimeIndex):
        ts = raw.index
    else:
        ts = pd.to_datetime(raw.index, utc=True)
    if ts.tz is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")

    cols = {c.lower(): c for c in raw.columns}
    open_col = cols.get("open", "Open")
    high_col = cols.get("high", "High")
    low_col = cols.get("low", "Low")
    close_col = cols.get("close", "Close")
    volume_col = cols.get("volume")

    volume = (
        raw[volume_col].astype(float)
        if volume_col and volume_col in raw.columns
        else pd.Series(float("nan"), index=raw.index)
    )
    return pd.DataFrame(
        {
            "ts": ts,
            "open": raw[open_col].astype(float),
            "high": raw[high_col].astype(float),
            "low": raw[low_col].astype(float),
            "close": raw[close_col].astype(float),
            "volume": volume,
        }
    )
