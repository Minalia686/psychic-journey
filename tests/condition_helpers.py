"""Shared test helpers for condition-engine tests."""

from __future__ import annotations

import pandas as pd

from engine.models import AssetClass, Instrument, SourceMapping


def make_bars(
    instrument_id: str,
    closes: list[float],
    *,
    start: str = "2024-01-02",
) -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=len(closes))
    ts = pd.to_datetime(dates, utc=True)
    return pd.DataFrame(
        {
            "ts": ts,
            "open": closes,
            "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes],
            "close": closes,
            "volume": [1000.0] * len(closes),
            "source": ["fixture"] * len(closes),
        }
    )


def equity(id: str, currency: str = "EUR", calendar: str = "XPAR") -> Instrument:
    return Instrument(
        id=id,
        name=id,
        asset_class=AssetClass.EQUITY,
        currency=currency,
        calendar=calendar,
        price_scale=1.0,
        sources=[SourceMapping(source="yfinance", symbol=id, priority=0)],
    )
