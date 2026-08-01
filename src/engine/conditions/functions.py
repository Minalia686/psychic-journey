"""DSL function registry (signatures only for M1).

M1 needs enough metadata to *validate* expressions: which functions exist, how
many arguments they take, and which arguments are canonical instrument ids (so
registry validation can reject references to unregistered instruments). Binding
these names to store + indicator implementations is a later milestone.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto


class ArgKind(Enum):
    INSTRUMENT = auto()
    PAIR = auto()
    CCY = auto()
    WINDOW = auto()
    LEVEL = auto()
    SERIES = auto()


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    args: tuple[ArgKind, ...]


def _spec(name: str, *args: ArgKind) -> FunctionSpec:
    return FunctionSpec(name=name, args=tuple(args))


_BAR_VALUE = (ArgKind.INSTRUMENT,)
_WINDOW_FN = (ArgKind.INSTRUMENT, ArgKind.WINDOW)

FUNCTIONS: dict[str, FunctionSpec] = {
    # Latest complete-bar values.
    "close": _spec("close", *_BAR_VALUE),
    "open": _spec("open", *_BAR_VALUE),
    "high": _spec("high", *_BAR_VALUE),
    "low": _spec("low", *_BAR_VALUE),
    "volume": _spec("volume", *_BAR_VALUE),
    # Window functions.
    "sma": _spec("sma", *_WINDOW_FN),
    "ema": _spec("ema", *_WINDOW_FN),
    "zscore": _spec("zscore", *_WINDOW_FN),
    "pct_change": _spec("pct_change", *_WINDOW_FN),
    "atr": _spec("atr", *_WINDOW_FN),
    "min_n": _spec("min_n", *_WINDOW_FN),
    "max_n": _spec("max_n", *_WINDOW_FN),
    "sma_volume": _spec("sma_volume", *_WINDOW_FN),
    # Cross-instrument.
    "ratio": _spec("ratio", ArgKind.INSTRUMENT, ArgKind.INSTRUMENT),
    "spread": _spec("spread", ArgKind.INSTRUMENT, ArgKind.INSTRUMENT),
    # FX / currency conversion.
    "fx": _spec("fx", ArgKind.PAIR),
    "in_ccy": _spec("in_ccy", ArgKind.INSTRUMENT, ArgKind.CCY),
    "max_n_ccy": _spec("max_n_ccy", ArgKind.INSTRUMENT, ArgKind.CCY, ArgKind.WINDOW),
    # Cross detection (previous vs latest bar).
    "cross_below": _spec("cross_below", ArgKind.INSTRUMENT, ArgKind.LEVEL),
    "cross_above": _spec("cross_above", ArgKind.INSTRUMENT, ArgKind.LEVEL),
    # Macro / positioning series (M8).
    "series": _spec("series", ArgKind.SERIES),
    "series_pctile": _spec("series_pctile", ArgKind.SERIES, ArgKind.WINDOW),
}

RESERVED: dict[str, str] = {
    "event_field": "milestone M9",
}
