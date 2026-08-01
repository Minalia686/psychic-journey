"""Canonical bar pipeline: tz, price_scale, dedupe, sort and quality flags."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pandas as pd
from pandas.tseries.offsets import CustomBusinessDay

from engine.config import CalendarConfig
from engine.models import AssetClass, Instrument, Resolution

_OHLC = ("open", "high", "low", "close")
_SCALE_RATIO_MIN = 50.0
_SCALE_RATIO_MAX = 200.0


@dataclass
class CanonicalResult:
    bars: pd.DataFrame
    gap: pd.Series
    stale: bool
    scale_suspect: bool


def canonicalize(
    df: pd.DataFrame,
    instrument: Instrument,
    calendar: CalendarConfig,
    *,
    resolution: Resolution = Resolution.D1,
    daily_grace_hours: float = 18.0,
    now: datetime | None = None,
    previous_bars: pd.DataFrame | None = None,
    scale_check_df: pd.DataFrame | None = None,
) -> CanonicalResult:
    """Run the canonical pipeline for one instrument's bar frame."""
    if df.empty:
        empty = _empty_bars()
        return CanonicalResult(
            bars=empty,
            gap=pd.Series(dtype=bool),
            stale=True,
            scale_suspect=False,
        )

    out = _normalize_timestamps(df)
    out = _apply_price_scale(out, instrument.price_scale)
    out = _drop_exact_duplicates(out)
    out = out.sort_values("ts").reset_index(drop=True)

    check_df = scale_check_df if scale_check_df is not None else df
    scale_suspect = _detect_scale_suspect(check_df, previous_bars, instrument)
    if scale_suspect:
        # SPEC: quarantine suspect bars — return previous state unchanged.
        prev = _normalize_timestamps(previous_bars) if previous_bars is not None else _empty_bars()
        if not prev.empty:
            prev = _apply_price_scale(prev, instrument.price_scale)
            prev = _drop_exact_duplicates(prev).sort_values("ts").reset_index(drop=True)
        gap = _flag_gaps(prev, instrument, calendar, resolution)
        stale = _is_stale(prev, resolution, daily_grace_hours, now)
        return CanonicalResult(bars=prev, gap=gap, stale=stale, scale_suspect=True)

    gap = _flag_gaps(out, instrument, calendar, resolution)
    stale = _is_stale(out, resolution, daily_grace_hours, now)
    return CanonicalResult(bars=out, gap=gap, stale=stale, scale_suspect=False)


def _empty_bars() -> pd.DataFrame:
    return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "source"])


def _normalize_timestamps(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or df.empty:
        return _empty_bars()
    out = df.copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    return out


def _apply_price_scale(df: pd.DataFrame, price_scale: float) -> pd.DataFrame:
    out = df.copy()
    for col in _OHLC:
        if col in out.columns:
            out[col] = out[col].astype(float) * price_scale
    return out


def _drop_exact_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    cols = ("ts", "open", "high", "low", "close", "volume", "source")
    subset = [c for c in cols if c in df.columns]
    return df.drop_duplicates(subset=subset, keep="last")


def _detect_scale_suspect(
    incoming: pd.DataFrame,
    previous_bars: pd.DataFrame | None,
    instrument: Instrument,
) -> bool:
    if instrument.asset_class != AssetClass.EQUITY:
        return False
    if previous_bars is None or previous_bars.empty or incoming.empty:
        return False

    new_median = float(incoming["close"].median())
    old_median = float(previous_bars["close"].median())
    if new_median <= 0 or old_median <= 0:
        return False

    ratio = new_median / old_median
    if ratio >= _SCALE_RATIO_MIN and ratio <= _SCALE_RATIO_MAX:
        return True
    inv = 1.0 / ratio
    return inv >= _SCALE_RATIO_MIN and inv <= _SCALE_RATIO_MAX


def _flag_gaps(
    df: pd.DataFrame,
    instrument: Instrument,
    calendar: CalendarConfig,
    resolution: Resolution,
) -> pd.Series:
    if df.empty or resolution != Resolution.D1:
        return pd.Series(False, index=df.index)

    bday = CustomBusinessDay(
        weekmask=calendar.weekmask,
        holidays=list(calendar.holidays),
    )
    tz = calendar.timezone
    local_dates = pd.to_datetime(df["ts"], utc=True).dt.tz_convert(tz).dt.normalize()

    gaps: list[bool] = [False]
    for i in range(1, len(local_dates)):
        start = local_dates.iloc[i - 1]
        end = local_dates.iloc[i]
        # Expected session dates strictly between the two bar dates.
        between = pd.date_range(start + timedelta(days=1), end - timedelta(days=1), freq=bday)
        gaps.append(len(between) > 0)

    return pd.Series(gaps, index=df.index)


def _is_stale(
    df: pd.DataFrame,
    resolution: Resolution,
    daily_grace_hours: float,
    now: datetime | None,
) -> bool:
    if df.empty:
        return True
    ref = now or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    else:
        ref = ref.astimezone(UTC)

    newest = pd.to_datetime(df["ts"].max(), utc=True).to_pydatetime()
    age_hours = (ref - newest).total_seconds() / 3600.0

    if resolution == Resolution.D1:
        return age_hours > daily_grace_hours
    if resolution == Resolution.H1:
        return age_hours > 2.0  # SPEC: 2× resolution for 24x7-style intraday (§8.2)
    return age_hours > daily_grace_hours
