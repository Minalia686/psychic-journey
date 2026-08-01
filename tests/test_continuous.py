from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from engine.models import Resolution, SourceMapping
from engine.processing.continuous import build_continuous
from engine.sources import SourceError, get_source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = ROOT / "fixtures" / "bars"
CONTRACT_ROOT = FIXTURE_ROOT / "contracts"


@pytest.fixture
def window() -> tuple[datetime, datetime]:
    return (
        datetime(2024, 1, 1, tzinfo=UTC),
        datetime(2024, 1, 31, tzinfo=UTC),
    )


def test_ccxt_reads_hourly_fixture(window: tuple[datetime, datetime]):
    source = get_source("ccxt:binance", fixture_root=FIXTURE_ROOT)
    mapping = SourceMapping(source="ccxt:binance", symbol="BTC/USDT", priority=0)
    start = datetime(2024, 1, 8, tzinfo=UTC)
    end = datetime(2024, 1, 9, tzinfo=UTC)
    df = source.fetch_bars(mapping, Resolution.H1, start, end)

    assert len(df) == 5
    assert df.attrs["complete"] is True
    assert df["ts"].dt.hour.nunique() >= 1


def test_unknown_ccxt_exchange_raises(window: tuple[datetime, datetime]):
    start, end = window
    source = get_source("ccxt:not_a_real_exchange_xyz", fixture_root=None)
    mapping = SourceMapping(source="ccxt:not_a_real_exchange_xyz", symbol="BTC/USDT", priority=0)
    with pytest.raises(SourceError, match="unknown exchange"):
        source.fetch_bars(mapping, Resolution.H1, start, end)


def test_build_continuous_ratio_adjusts_roll_gap():
    hgz = pd.read_csv(CONTRACT_ROOT / "HGZ24" / "1d.csv", parse_dates=["ts"])
    hgh = pd.read_csv(CONTRACT_ROOT / "HGH25" / "1d.csv", parse_dates=["ts"])
    if hgz["ts"].dt.tz is None:
        hgz["ts"] = hgz["ts"].dt.tz_localize("UTC")
    if hgh["ts"].dt.tz is None:
        hgh["ts"] = hgh["ts"].dt.tz_localize("UTC")

    result = build_continuous(
        ["HGZ24", "HGH25"],
        "volume_switch",
        "ratio",
        contract_bars={"HGZ24": hgz, "HGH25": hgh},
    )

    assert len(result) == 7
    roll_factor = 4.12 / 3.58
    pre_roll = result[result["ts"] == pd.Timestamp("2024-01-05", tz="UTC")]
    assert pre_roll["close"].iloc[0] == pytest.approx(4.10 * roll_factor, rel=1e-6)
    post_roll = result[result["ts"] == pd.Timestamp("2024-01-09", tz="UTC")]
    assert post_roll["close"].iloc[0] == pytest.approx(3.60)
