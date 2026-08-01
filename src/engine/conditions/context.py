"""Runtime evaluation context: canonical bars + indicator bindings."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from engine.models import Instrument, Resolution, SeriesSpec
from engine.processing import indicators as ind
from engine.store import series as seriesmod


class EvaluationContext:
    """Provides DSL function implementations over in-memory canonical bar frames."""

    def __init__(
        self,
        instruments: dict[str, Instrument],
        bars: dict[str, pd.DataFrame],
        *,
        series: dict[str, pd.DataFrame] | None = None,
        series_specs: dict[str, SeriesSpec] | None = None,
        resolution: Resolution = Resolution.D1,
    ) -> None:
        self.instruments = instruments
        self._bars = bars
        self._series = series or {}
        self.series_specs = series_specs or {}
        self.resolution = resolution

    @property
    def bars(self) -> dict[str, pd.DataFrame]:
        return self._bars

    @property
    def series_data(self) -> dict[str, pd.DataFrame]:
        return self._series

    def series_frame(self, series_id: str) -> pd.DataFrame:
        df = self._series.get(series_id)
        if df is None or df.empty:
            return pd.DataFrame(columns=["ts", "value", "source"])
        return df.sort_values("ts").reset_index(drop=True)

    def series_value(self, series_id: str) -> float:
        df = self.series_frame(series_id)
        if df.empty:
            return float("nan")
        return float(df["value"].iloc[-1])

    def series_pctile(self, series_id: str, window: int) -> float:
        df = self.series_frame(series_id)
        if df.empty:
            return float("nan")
        values = df["value"].tail(window)
        if values.empty:
            return float("nan")
        current = float(values.iloc[-1])
        return seriesmod.percentile_rank(values, current)

    def dataframe(self, instrument_id: str) -> pd.DataFrame:
        df = self._bars.get(instrument_id)
        if df is None or df.empty:
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "source"])
        return df.sort_values("ts").reset_index(drop=True)

    def latest_bar_ts(self, instrument_id: str) -> datetime | None:
        df = self.dataframe(instrument_id)
        if df.empty:
            return None
        ts = pd.to_datetime(df["ts"].iloc[-1], utc=True).to_pydatetime()
        return ts

    def evaluation_bar_ts(self, instrument_ids: set[str]) -> datetime | None:
        timestamps = [self.latest_bar_ts(i) for i in instrument_ids]
        timestamps = [t for t in timestamps if t is not None]
        if not timestamps:
            return None
        return max(timestamps)

    def evaluation_series_ts(self, series_ids: set[str]) -> datetime | None:
        timestamps: list[datetime] = []
        for series_id in series_ids:
            df = self.series_frame(series_id)
            if df.empty:
                continue
            ts = pd.to_datetime(df["ts"].iloc[-1], utc=True).to_pydatetime()
            timestamps.append(ts)
        if not timestamps:
            return None
        return max(timestamps)

    def bar_value(self, instrument_id: str, column: str) -> float:
        df = self.dataframe(instrument_id)
        if df.empty:
            return float("nan")
        return float(df[column].iloc[-1])

    def close(self, instrument_id: str) -> float:
        return self.bar_value(instrument_id, "close")

    def open(self, instrument_id: str) -> float:
        return self.bar_value(instrument_id, "open")

    def high(self, instrument_id: str) -> float:
        return self.bar_value(instrument_id, "high")

    def low(self, instrument_id: str) -> float:
        return self.bar_value(instrument_id, "low")

    def volume(self, instrument_id: str) -> float:
        return self.bar_value(instrument_id, "volume")

    def sma(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "close", ind.sma, window)

    def ema(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "close", ind.ema, window)

    def zscore(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "close", ind.zscore, window)

    def pct_change(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "close", ind.pct_change, window)

    def atr(self, instrument_id: str, window: int) -> float:
        df = self.dataframe(instrument_id)
        if df.empty:
            return float("nan")
        series = ind.atr(df, window)
        return float(series.iloc[-1])

    def min_n(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "close", ind.min_n, window)

    def max_n(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "close", ind.max_n, window)

    def sma_volume(self, instrument_id: str, window: int) -> float:
        return self._window_value(instrument_id, "volume", ind.sma, window)

    def ratio(self, left_id: str, right_id: str) -> float:
        right = self.close(right_id)
        if right == 0 or pd.isna(right):
            return float("nan")
        return self.close(left_id) / right

    def spread(self, left_id: str, right_id: str) -> float:
        return self.close(left_id) - self.close(right_id)

    def fx(self, pair_id: str) -> float:
        return self.close(pair_id)

    def in_ccy(self, instrument_id: str, ccy: str) -> float:
        inst = self.instruments[instrument_id]
        price = self.close(instrument_id)
        if inst.currency == ccy:
            return price
        rate = self._fx_rate(inst.currency, ccy)
        return price * rate

    def max_n_ccy(self, instrument_id: str, ccy: str, window: int) -> float:
        inst = self.instruments[instrument_id]
        df = self.dataframe(instrument_id)
        if df.empty:
            return float("nan")
        if inst.currency == ccy:
            series = ind.max_n(df["close"], window)
            return float(series.iloc[-1])
        converted = df["close"] * self._fx_rate(inst.currency, ccy)
        series = ind.max_n(converted, window)
        return float(series.iloc[-1])

    def cross_below(self, instrument_id: str, level: float) -> bool:
        df = self.dataframe(instrument_id)
        if len(df) < 2:
            return False
        prev = float(df["close"].iloc[-2])
        latest = float(df["close"].iloc[-1])
        return prev >= level and latest < level

    def cross_above(self, instrument_id: str, level: float) -> bool:
        df = self.dataframe(instrument_id)
        if len(df) < 2:
            return False
        prev = float(df["close"].iloc[-2])
        latest = float(df["close"].iloc[-1])
        return prev <= level and latest > level

    def _window_value(
        self,
        instrument_id: str,
        column: str,
        fn,
        window: int,
    ) -> float:
        df = self.dataframe(instrument_id)
        if df.empty:
            return float("nan")
        series = fn(df[column], window)
        return float(series.iloc[-1])

    def _fx_rate(self, from_ccy: str, to_ccy: str) -> float:
        direct = f"{from_ccy}{to_ccy}"
        inverse = f"{to_ccy}{from_ccy}"
        if direct in self.instruments:
            return self.close(direct)
        if inverse in self.instruments:
            rate = self.close(inverse)
            if rate == 0 or pd.isna(rate):
                return float("nan")
            return 1.0 / rate
        raise KeyError(f"no FX pair registered for {from_ccy}->{to_ccy}")
