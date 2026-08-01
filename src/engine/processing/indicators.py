"""Pure indicator functions over price series and OHLC frames.

All windowed functions return NaN until the lookback is satisfied
(``min_periods=n`` on rolling/ewm calculations).
"""

from __future__ import annotations

import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    """Simple moving average over ``n`` periods."""
    _require_positive(n)
    return s.rolling(window=n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    """Exponential moving average with span ``n`` (``adjust=False``)."""
    _require_positive(n)
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def zscore(s: pd.Series, n: int) -> pd.Series:
    """Rolling z-score: ``(s - mean_n) / std_n``."""
    _require_positive(n)
    mean = s.rolling(window=n, min_periods=n).mean()
    std = s.rolling(window=n, min_periods=n).std(ddof=0)
    return (s - mean) / std


def pct_change(s: pd.Series, n: int) -> pd.Series:
    """Fractional change over ``n`` periods."""
    _require_positive(n)
    return s.pct_change(periods=n)


def min_n(s: pd.Series, n: int) -> pd.Series:
    """Rolling minimum over ``n`` periods."""
    _require_positive(n)
    return s.rolling(window=n, min_periods=n).min()


def max_n(s: pd.Series, n: int) -> pd.Series:
    """Rolling maximum over ``n`` periods."""
    _require_positive(n)
    return s.rolling(window=n, min_periods=n).max()


def atr(df: pd.DataFrame, n: int) -> pd.Series:
    """Average true range over ``n`` periods."""
    _require_positive(n)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.rolling(window=n, min_periods=n).mean()


def _require_positive(n: int) -> None:
    if n <= 0:
        raise ValueError(f"window must be positive, got {n}")
