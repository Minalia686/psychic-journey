"""Pluggable market-data source adapters."""

from engine.sources import cftc_cot_source as _cftc_cot_source  # noqa: F401
from engine.sources import eia_source as _eia_source  # noqa: F401
from engine.sources import fred_source as _fred_source  # noqa: F401
from engine.sources.base import DataSource, SourceError, get_source, register_source
from engine.sources.stooq_source import StooqSource
from engine.sources.yfinance_source import YFinanceSource

__all__ = [
    "DataSource",
    "SourceError",
    "StooqSource",
    "YFinanceSource",
    "get_source",
    "register_source",
]
