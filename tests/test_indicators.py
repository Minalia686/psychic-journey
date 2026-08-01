from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from engine.config import CalendarConfig
from engine.models import AssetClass, Instrument, SourceMapping
from engine.processing.canonical import canonicalize
from engine.processing.indicators import atr, ema, max_n, min_n, pct_change, sma, zscore

GOLDEN = Path(__file__).resolve().parent / "golden"


def _load_close_series() -> pd.Series:
    df = pd.read_csv(GOLDEN / "close_series.csv", parse_dates=["ts"])
    return df["close"]


def test_golden_sma():
    close = _load_close_series()
    expected = pd.read_csv(GOLDEN / "sma_expected.csv")
    for _, row in expected.iterrows():
        n = int(row["window"])
        idx = int(row["index"])
        got = sma(close, n).iloc[idx]
        assert got == pytest.approx(row["value"]), f"sma({n}) at {idx}"


def test_golden_ema():
    close = _load_close_series()
    expected = pd.read_csv(GOLDEN / "ema_expected.csv")
    for _, row in expected.iterrows():
        n = int(row["window"])
        idx = int(row["index"])
        got = ema(close, n).iloc[idx]
        assert got == pytest.approx(row["value"]), f"ema({n}) at {idx}"


def test_indicator_warmup_is_nan():
    close = _load_close_series()
    assert pd.isna(sma(close, 3).iloc[0])
    assert pd.isna(sma(close, 3).iloc[1])
    assert pd.isna(ema(close, 5).iloc[3])


def test_pct_change_min_max_zscore_atr():
    close = _load_close_series()
    df = pd.read_csv(GOLDEN / "close_series.csv", parse_dates=["ts"])

    assert pct_change(close, 1).iloc[1] == pytest.approx(0.1)
    assert min_n(close, 3).iloc[2] == pytest.approx(10.0)
    assert max_n(close, 3).iloc[2] == pytest.approx(12.0)

    z = zscore(close, 3)
    assert z.iloc[2] == pytest.approx(1.224744871391589)

    atr_val = atr(df, 3)
    assert atr_val.iloc[2] == pytest.approx(1.3333333333333333)


def test_pence_scaling():
    raw = pd.read_csv(GOLDEN / "rr_l_pence_raw.csv", parse_dates=["ts"])
    expected = pd.read_csv(GOLDEN / "rr_l_pence_scaled.csv")
    instrument = Instrument(
        id="RR_L",
        name="Rolls-Royce",
        asset_class=AssetClass.EQUITY,
        currency="GBP",
        calendar="XLON",
        price_scale=0.01,
        sources=[SourceMapping(source="yfinance", symbol="RR.L", priority=0)],
    )
    calendar = CalendarConfig(
        timezone="Europe/London",
        weekmask="Mon Tue Wed Thu Fri",
        session_close="16:30",
    )
    result = canonicalize(
        raw,
        instrument,
        calendar,
        now=datetime(2024, 1, 9, tzinfo=UTC),
    )
    scaled = result.bars["close"].round(3).tolist()
    assert scaled == expected["close"].round(3).tolist()
    assert not result.scale_suspect


def test_gap_flagging():
    raw = pd.read_csv(GOLDEN / "gap_bars.csv", parse_dates=["ts"])
    instrument = Instrument(
        id="GAP_TEST",
        name="Gap test",
        asset_class=AssetClass.EQUITY,
        currency="GBP",
        calendar="XLON",
        price_scale=1.0,
        sources=[SourceMapping(source="yfinance", symbol="TEST.L", priority=0)],
    )
    calendar = CalendarConfig(
        timezone="Europe/London",
        weekmask="Mon Tue Wed Thu Fri",
        session_close="16:30",
    )
    result = canonicalize(
        raw,
        instrument,
        calendar,
        now=datetime(2024, 1, 5, tzinfo=UTC),
    )
    assert bool(result.gap.iloc[0]) is False
    assert bool(result.gap.iloc[1]) is True


def test_scale_suspect_quarantines():
    previous = pd.read_csv(GOLDEN / "rr_l_pence_raw.csv", parse_dates=["ts"]).iloc[:2]
    bad = pd.read_csv(GOLDEN / "rr_l_pence_raw.csv", parse_dates=["ts"]).copy()
    bad.loc[bad.index >= 2, ["open", "high", "low", "close"]] *= 100

    instrument = Instrument(
        id="RR_L",
        name="Rolls-Royce",
        asset_class=AssetClass.EQUITY,
        currency="GBP",
        calendar="XLON",
        price_scale=0.01,
        sources=[SourceMapping(source="yfinance", symbol="RR.L", priority=0)],
    )
    calendar = CalendarConfig(
        timezone="Europe/London",
        weekmask="Mon Tue Wed Thu Fri",
        session_close="16:30",
    )

    good = canonicalize(previous, instrument, calendar, now=datetime(2024, 1, 9, tzinfo=UTC))
    suspect = canonicalize(
        bad,
        instrument,
        calendar,
        now=datetime(2024, 1, 9, tzinfo=UTC),
        previous_bars=previous,
        scale_check_df=bad.iloc[2:],
    )
    assert suspect.scale_suspect
    assert len(suspect.bars) == len(good.bars)
