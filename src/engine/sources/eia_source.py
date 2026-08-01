"""EIA energy inventory series adapter (M8)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from engine.models import SeriesSourceMapping
from engine.sources.series_base import (
    SeriesError,
    SeriesSource,
    TokenBucket,
    read_fixture_series_csv,
    register_series_source,
)


@register_series_source
class EiaSource(SeriesSource):
    name = "eia"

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
            path = self._fixture_root / "eia" / f"{mapping.symbol}.csv"
            return read_fixture_series_csv(path, self.name)

        raise SeriesError(
            f"{self.name}: live EIA fetch is not configured; use fixture mode for offline runs"
        )


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
