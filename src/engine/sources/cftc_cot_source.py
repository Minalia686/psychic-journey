"""CFTC COT weekly positioning CSV adapter (M8)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from engine.models import SeriesSourceMapping
from engine.sources.series_base import (
    SeriesError,
    SeriesSource,
    TokenBucket,
    normalize_series,
    register_series_source,
)


@register_series_source
class CftcCotSource(SeriesSource):
    name = "cftc_cot"

    def __init__(
        self,
        *,
        fixture_root: Path | None = None,
        rate_limit_rpm: int = 30,
    ) -> None:
        self._fixture_root = fixture_root
        self._bucket = TokenBucket(rate_limit_rpm)

    def fetch_series(
        self,
        mapping: SeriesSourceMapping,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        if self._fixture_root is not None:
            path = self._fixture_root / "cftc_cot" / f"{mapping.symbol}.csv"
            if not path.exists():
                raise SeriesError(f"{self.name}: fixture not found: {path}")
            raw = pd.read_csv(path, parse_dates=["report_date"])
            return _from_cot_csv(raw, mapping.symbol, self.name)

        raise SeriesError(
            f"{self.name}: live CFTC fetch is not configured; use fixture mode for offline runs"
        )


def _from_cot_csv(raw: pd.DataFrame, symbol: str, source_name: str) -> pd.DataFrame:
    required = {"report_date", "market", "noncomm_long", "noncomm_short"}
    missing = required - set(raw.columns)
    if missing:
        raise SeriesError(f"{source_name}: COT CSV missing columns {sorted(missing)}")

    market_key = symbol.upper()
    subset = raw[raw["market"].str.upper().str.contains(market_key, na=False)]
    if subset.empty:
        raise SeriesError(f"{source_name}: no COT rows for market {symbol!r}")

    ts = pd.to_datetime(subset["report_date"], utc=True)
    net = subset["noncomm_long"].astype(float) - subset["noncomm_short"].astype(float)
    df = pd.DataFrame({"ts": ts, "value": net})
    return normalize_series(df, source_name, complete=True)
