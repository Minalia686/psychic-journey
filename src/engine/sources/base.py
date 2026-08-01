"""DataSource ABC, shared errors, rate limiting and source registry."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pandas as pd

from engine.models import Resolution, SourceMapping

_BAR_COLUMNS = ("ts", "open", "high", "low", "close", "volume")


class SourceError(Exception):
    """Raised when a data source cannot return complete bar data."""


class DataSource(ABC):
    """Abstract adapter translating a source-native symbol into canonical bar rows."""

    name: str

    @abstractmethod
    def fetch_bars(
        self,
        mapping: SourceMapping,
        resolution: Resolution,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        """Return OHLCV bars with tz-aware UTC ``ts`` and native feed prices.

        The returned frame must include ``df.attrs['complete']`` (bool). Raise
        ``SourceError`` on any failure; never silently return partial data.
        """


class TokenBucket:
    """Simple per-source request throttle (§6)."""

    def __init__(self, requests_per_minute: int) -> None:
        self._capacity = max(requests_per_minute, 1)
        self._tokens = float(self._capacity)
        self._last_refill = time.monotonic()

    def acquire(self) -> None:
        while True:
            now = time.monotonic()
            elapsed = now - self._last_refill
            if elapsed >= 60.0:
                self._tokens = float(self._capacity)
                self._last_refill = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return
            sleep_for = (1.0 - self._tokens) * (60.0 / self._capacity)
            time.sleep(max(sleep_for, 0.01))


def with_retries[T](
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_delay: float = 0.5,
) -> T:
    """Call ``fn`` up to ``attempts`` times with jittered exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt == attempts - 1:
                break
            delay = base_delay * (2**attempt) * (0.5 + random.random())
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def normalize_bars(df: pd.DataFrame, source_name: str, *, complete: bool) -> pd.DataFrame:
    """Validate adapter output shape and attach metadata attrs."""
    missing = [c for c in _BAR_COLUMNS if c not in df.columns]
    if missing:
        raise SourceError(f"{source_name}: missing columns {missing}")

    out = df.loc[:, list(_BAR_COLUMNS)].copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["ts", "open", "high", "low", "close"])
    out = out.sort_values("ts").reset_index(drop=True)
    out.attrs["complete"] = complete
    out.attrs["source"] = source_name
    return out


def read_fixture_csv(path: Path, source_name: str) -> pd.DataFrame:
    """Load deterministic offline bar data for tests (fixtures/bars/...)."""
    if not path.exists():
        raise SourceError(f"{source_name}: fixture not found: {path}")
    df = pd.read_csv(path, parse_dates=["ts"])
    if df["ts"].dt.tz is None:
        df["ts"] = df["ts"].dt.tz_localize("UTC")
    else:
        df["ts"] = df["ts"].dt.tz_convert("UTC")
    return normalize_bars(df, source_name, complete=True)


_SOURCE_REGISTRY: dict[str, type[DataSource]] = {}


def register_source(cls: type[DataSource]) -> type[DataSource]:
    _SOURCE_REGISTRY[cls.name] = cls
    return cls


def get_source(
    name: str,
    *,
    fixture_root: Path | None = None,
    rate_limit_rpm: int = 30,
) -> DataSource:
    """Instantiate a registered source adapter by name."""
    if name.startswith("ccxt:"):
        from engine.sources.ccxt_source import CcxtSource

        exchange_id = name.split(":", 1)[1]
        return CcxtSource(
            exchange_id,
            fixture_root=fixture_root,
            rate_limit_rpm=rate_limit_rpm,
        )
    try:
        cls = _SOURCE_REGISTRY[name]
    except KeyError as exc:
        raise SourceError(f"unknown data source {name!r}") from exc
    return cls(fixture_root=fixture_root, rate_limit_rpm=rate_limit_rpm)
