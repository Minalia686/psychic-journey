"""yfinance primary bar adapter."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import yfinance as yf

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
class YFinanceSource(DataSource):
    name = "yfinance"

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
            path = self._fixture_root / "yfinance" / f"{mapping.symbol}.csv"
            return read_fixture_csv(path, self.name)

        if resolution not in {Resolution.D1, Resolution.H1}:
            raise SourceError(f"{self.name}: unsupported resolution {resolution.value!r}")

        start_utc = _as_utc(start)
        end_utc = _as_utc(end)
        if start_utc >= end_utc:
            empty = _empty_bars()
            empty.attrs["complete"] = True
            empty.attrs["source"] = self.name
            return empty

        def _download() -> pd.DataFrame:
            self._bucket.acquire()
            ticker = yf.Ticker(mapping.symbol)
            # yfinance end is exclusive; add one day so the last session is included.
            raw = ticker.history(
                start=start_utc.date().isoformat(),
                end=(end_utc + pd.Timedelta(days=1)).date().isoformat(),
                interval=resolution.value,
                auto_adjust=False,
            )
            if raw is None or raw.empty:
                raise SourceError(f"{self.name}: no data for {mapping.symbol!r}")
            return _from_yfinance(raw)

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


def _empty_bars() -> pd.DataFrame:
    return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])


def _from_yfinance(raw: pd.DataFrame) -> pd.DataFrame:
    if isinstance(raw.index, pd.DatetimeIndex):
        ts = raw.index
    else:
        ts = pd.to_datetime(raw.index, utc=True)
    if ts.tz is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")

    volume = raw["Volume"] if "Volume" in raw.columns else pd.Series(float("nan"), index=raw.index)
    return pd.DataFrame(
        {
            "ts": ts,
            "open": raw["Open"].astype(float),
            "high": raw["High"].astype(float),
            "low": raw["Low"].astype(float),
            "close": raw["Close"].astype(float),
            "volume": volume.astype(float),
        }
    )
