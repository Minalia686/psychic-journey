from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from engine.store import bars as barsmod

ROOT = Path(__file__).resolve().parents[1]


def test_bar_age_hours_none_when_empty():
    df = pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "source"])
    assert barsmod.bar_age_hours(df) is None


def test_bar_age_hours_computes_from_newest_bar():
    df = pd.DataFrame(
        {
            "ts": pd.to_datetime(["2024-01-08T00:00:00+00:00"], utc=True),
            "open": [1.0],
            "high": [1.0],
            "low": [1.0],
            "close": [1.0],
            "volume": [0.0],
            "source": ["yfinance"],
        }
    )
    now = datetime(2024, 1, 10, 12, 0, tzinfo=UTC)
    age = barsmod.bar_age_hours(df, now=now)
    assert age == pytest.approx(60.0)
