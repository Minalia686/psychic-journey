"""FRED macro series adapter (M8)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from engine.models import SeriesSourceMapping
from engine.sources.series_base import (
    SeriesError,
    SeriesSource,
    TokenBucket,
    normalize_series,
    read_fixture_series_csv,
    register_series_source,
    with_retries,
)


@register_series_source
class FredSource(SeriesSource):
    name = "fred"

    def __init__(
        self,
        *,
        fixture_root: Path | None = None,
        rate_limit_rpm: int = 30,
    ) -> None:
        self._fixture_root = fixture_root
        self._bucket = TokenBucket(rate_limit_rpm)

    def fetch_series(
        self,
        mapping: SeriesSourceMapping,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        if self._fixture_root is not None:
            path = self._fixture_root / "fred" / f"{mapping.symbol}.csv"
            return read_fixture_series_csv(path, self.name)

        start_utc = _as_utc(start)
        end_utc = _as_utc(end)
        if start_utc >= end_utc:
            return _empty(self.name)

        def _download() -> pd.DataFrame:
            self._bucket.acquire()
            import pandas_datareader.data as web

            raw = web.DataReader(
                mapping.symbol,
                "fred",
                start=start_utc.date(),
                end=end_utc.date(),
            )
            if raw is None or raw.empty:
                raise SeriesError(f"{self.name}: no data for {mapping.symbol!r}")
            col = raw.columns[0]
            ts = pd.to_datetime(raw.index, utc=True)
            return pd.DataFrame({"ts": ts, "value": raw[col].astype(float)})

        try:
            df = with_retries(_download)
        except SeriesError:
            raise
        except Exception as exc:
            raise SeriesError(f"{self.name}: fetch failed for {mapping.symbol!r}: {exc}") from exc
        return normalize_series(df, self.name, complete=True)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _empty(source_name: str) -> pd.DataFrame:
    empty = pd.DataFrame(columns=["ts", "value"])
    empty.attrs["complete"] = True
    empty.attrs["source"] = source_name
    return empty
