from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.models import Resolution, SourceMapping
from engine.sources import SourceError, YFinanceSource
from engine.sources.stooq_source import StooqSource

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = ROOT / "fixtures" / "bars"


@pytest.fixture
def window() -> tuple[datetime, datetime]:
    return (
        datetime(2024, 1, 1, tzinfo=UTC),
        datetime(2024, 1, 31, tzinfo=UTC),
    )


def test_yfinance_reads_fixture_csv(window: tuple[datetime, datetime]):
    start, end = window
    source = YFinanceSource(fixture_root=FIXTURE_ROOT)
    mapping = SourceMapping(source="yfinance", symbol="SAF.PA", priority=0)
    df = source.fetch_bars(mapping, Resolution.D1, start, end)

    assert len(df) == 5
    assert df.attrs["complete"] is True
    assert df["ts"].dt.tz is not None
    assert (df["close"] > 0).all()


def test_stooq_reads_fixture_csv(window: tuple[datetime, datetime]):
    start, end = window
    source = StooqSource(fixture_root=FIXTURE_ROOT)
    mapping = SourceMapping(source="stooq", symbol="SAF.PA", priority=1)
    df = source.fetch_bars(mapping, Resolution.D1, start, end)

    assert len(df) == 5
    assert df.attrs["complete"] is True


def test_fixture_missing_raises(window: tuple[datetime, datetime]):
    start, end = window
    source = YFinanceSource(fixture_root=FIXTURE_ROOT)
    mapping = SourceMapping(source="yfinance", symbol="NOPE.MISSING", priority=0)
    with pytest.raises(SourceError, match="fixture not found"):
        source.fetch_bars(mapping, Resolution.D1, start, end)
