"""Pluggable market-data source adapters."""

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
