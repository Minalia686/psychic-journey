from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from engine.models import Resolution
from engine.store import bars as barsmod

ROOT = Path(__file__).resolve().parents[1]


def _sample_rows() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ts": pd.to_datetime(
                [
                    "2024-01-02T00:00:00+00:00",
                    "2024-01-03T00:00:00+00:00",
                ],
                utc=True,
            ),
            "open": [100.0, 101.0],
            "high": [101.0, 102.0],
            "low": [99.0, 100.0],
            "close": [100.5, 101.5],
            "volume": [1000.0, 1100.0],
            "source": ["yfinance", "yfinance"],
        }
    )


def test_upsert_is_idempotent(tmp_path: Path):
    path = barsmod.parquet_path(tmp_path, "SAF_PA", Resolution.D1)
    rows = _sample_rows()

    barsmod.upsert_bars(path, rows)
    first_bytes = path.read_bytes()

    barsmod.upsert_bars(path, rows)
    second_bytes = path.read_bytes()

    assert first_bytes == second_bytes
    stored = barsmod.read_bars(path)
    assert len(stored) == 2


def test_upsert_keeps_last_on_duplicate_ts(tmp_path: Path):
    path = barsmod.parquet_path(tmp_path, "SAF_PA", Resolution.D1)
    initial = _sample_rows()
    barsmod.upsert_bars(path, initial)

    updated = initial.copy()
    updated.loc[0, "close"] = 999.0
    barsmod.upsert_bars(path, updated)

    stored = barsmod.read_bars(path)
    assert stored.loc[stored["ts"] == initial.loc[0, "ts"], "close"].iloc[0] == 999.0


def test_newest_bar_ts_and_age(tmp_path: Path):
    path = barsmod.parquet_path(tmp_path, "SAF_PA", Resolution.D1)
    barsmod.upsert_bars(path, _sample_rows())
    stored = barsmod.read_bars(path)

    newest = barsmod.newest_bar_ts(stored)
    assert newest == datetime(2024, 1, 3, tzinfo=UTC)

    age = barsmod.bar_age_hours(stored, now=datetime(2024, 1, 4, tzinfo=UTC))
    assert age == pytest.approx(24.0)


def test_read_missing_returns_empty(tmp_path: Path):
    path = barsmod.parquet_path(tmp_path, "MISSING", Resolution.D1)
    df = barsmod.read_bars(path)
    assert df.empty
    assert list(df.columns) == ["ts", "open", "high", "low", "close", "volume", "source"]
