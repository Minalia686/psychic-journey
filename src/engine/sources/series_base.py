"""SeriesSource ABC for macro/positioning data (M8)."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pandas as pd

from engine.models import SeriesSourceMapping

_SERIES_COLUMNS = ("ts", "value")


class SeriesError(Exception):
    """Raised when a series source cannot return complete data."""


class SeriesSource(ABC):
    """Abstract adapter for macro/positioning series."""

    name: str

    @abstractmethod
    def fetch_series(
        self,
        mapping: SeriesSourceMapping,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        """Return rows with tz-aware UTC ``ts`` and ``value``.

        Set ``df.attrs['complete'] = True`` on success; raise ``SeriesError`` on failure.
        """


class TokenBucket:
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


def normalize_series(df: pd.DataFrame, source_name: str, *, complete: bool) -> pd.DataFrame:
    missing = [c for c in _SERIES_COLUMNS if c not in df.columns]
    if missing:
        raise SeriesError(f"{source_name}: missing columns {missing}")
    out = df.loc[:, list(_SERIES_COLUMNS)].copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    out["value"] = pd.to_numeric(out["value"], errors="coerce")
    out = out.dropna(subset=["ts", "value"])
    out = out.sort_values("ts").reset_index(drop=True)
    out.attrs["complete"] = complete
    out.attrs["source"] = source_name
    return out


def read_fixture_series_csv(path: Path, source_name: str) -> pd.DataFrame:
    if not path.exists():
        raise SeriesError(f"{source_name}: fixture not found: {path}")
    df = pd.read_csv(path, parse_dates=["ts"])
    if df["ts"].dt.tz is None:
        df["ts"] = df["ts"].dt.tz_localize("UTC")
    else:
        df["ts"] = df["ts"].dt.tz_convert("UTC")
    return normalize_series(df, source_name, complete=True)


_SOURCE_REGISTRY: dict[str, type[SeriesSource]] = {}


def register_series_source(cls: type[SeriesSource]) -> type[SeriesSource]:
    _SOURCE_REGISTRY[cls.name] = cls
    return cls


def get_series_source(
    name: str,
    *,
    fixture_root: Path | None = None,
    rate_limit_rpm: int = 30,
) -> SeriesSource:
    try:
        cls = _SOURCE_REGISTRY[name]
    except KeyError as exc:
        raise SeriesError(f"unknown series source {name!r}") from exc
    return cls(fixture_root=fixture_root, rate_limit_rpm=rate_limit_rpm)
