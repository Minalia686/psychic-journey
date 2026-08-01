"""ccxt exchange adapter (M7) — crypto and other ccxt-backed markets."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from engine.models import Resolution, SourceMapping
from engine.sources.base import (
    DataSource,
    SourceError,
    TokenBucket,
    normalize_bars,
    read_fixture_csv,
    with_retries,
)

_CCXT_TIMEFRAMES = {
    Resolution.D1: "1d",
    Resolution.H1: "1h",
}


class CcxtSource(DataSource):
    """Fetch OHLCV via ccxt. Source name is ``ccxt:<exchange_id>`` (e.g. ``ccxt:binance``)."""

    def __init__(
        self,
        exchange_id: str,
        *,
        fixture_root: Path | None = None,
        rate_limit_rpm: int = 30,
    ) -> None:
        self.exchange_id = exchange_id
        self.name = f"ccxt:{exchange_id}"
        self._fixture_root = fixture_root
        self._bucket = TokenBucket(rate_limit_rpm)

    def fetch_bars(
        self,
        mapping: SourceMapping,
        resolution: Resolution,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        if resolution not in _CCXT_TIMEFRAMES:
            raise SourceError(f"{self.name}: unsupported resolution {resolution.value!r}")

        if self._fixture_root is not None:
            return self._read_fixture(mapping, resolution)

        start_utc = _as_utc(start)
        end_utc = _as_utc(end)
        if start_utc >= end_utc:
            return _empty_bars(self.name)

        timeframe = _CCXT_TIMEFRAMES[resolution]
        since_ms = int(start_utc.timestamp() * 1000)

        def _download() -> pd.DataFrame:
            self._bucket.acquire()
            import ccxt

            exchange_cls = getattr(ccxt, self.exchange_id, None)
            if exchange_cls is None:
                raise SourceError(f"{self.name}: unknown exchange {self.exchange_id!r}")
            exchange = exchange_cls({"enableRateLimit": True})
            rows = exchange.fetch_ohlcv(
                mapping.symbol,
                timeframe=timeframe,
                since=since_ms,
            )
            if not rows:
                raise SourceError(f"{self.name}: no data for {mapping.symbol!r}")
            return _from_ccxt(rows)

        try:
            df = with_retries(_download)
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(f"{self.name}: fetch failed for {mapping.symbol!r}: {exc}") from exc

        df = df[(df["ts"] >= start_utc) & (df["ts"] < end_utc)]
        return normalize_bars(df, self.name, complete=True)

    def _read_fixture(self, mapping: SourceMapping, resolution: Resolution) -> pd.DataFrame:
        symbol_file = mapping.symbol.replace("/", "_")
        path = (
            self._fixture_root
            / "ccxt"
            / self.exchange_id
            / f"{symbol_file}_{resolution.value}.csv"
        )
        if not path.exists():
            path = self._fixture_root / "ccxt" / self.exchange_id / f"{symbol_file}.csv"
        return read_fixture_csv(path, self.name)


def _from_ccxt(rows: list) -> pd.DataFrame:
    ts = pd.to_datetime([row[0] for row in rows], unit="ms", utc=True)
    return pd.DataFrame(
        {
            "ts": ts,
            "open": [float(row[1]) for row in rows],
            "high": [float(row[2]) for row in rows],
            "low": [float(row[3]) for row in rows],
            "close": [float(row[4]) for row in rows],
            "volume": [float(row[5]) for row in rows],
        }
    )


def _empty_bars(source_name: str) -> pd.DataFrame:
    empty = pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
    empty.attrs["complete"] = True
    empty.attrs["source"] = source_name
    return empty


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
