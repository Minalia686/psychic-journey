"""Pydantic v2 domain models and manifest schemas.

The backbone knows no tickers: every instrument and strategy is user data loaded
from YAML and validated against these schemas. Core code never hardcodes a symbol.
"""

from __future__ import annotations

import re
from datetime import date
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

# Duration strings such as "1d", "7d", "12h", "2w". Parsing into timedeltas is a
# later milestone (freshness gate); at load time we only enforce the shape.
_DURATION_RE = re.compile(r"^\d+[hdw]$")

# ISO-4217 alphabetic codes only. "GBp" (pence) is invalid — pence feeds are
# handled via price_scale + currency: GBP in the registry instead.
_ISO4217_RE = re.compile(r"^[A-Z]{3}$")


class _Base(BaseModel):
    """Base model: forbid unknown fields so typos in user YAML fail loudly."""

    model_config = ConfigDict(extra="forbid")


class AssetClass(str, Enum):
    EQUITY = "equity"
    COMMODITY_FUTURE = "commodity_future"
    COMMODITY_SPOT = "commodity_spot"
    CRYPTO = "crypto"
    FX = "fx"
    INDEX = "index"


class Resolution(str, Enum):
    D1 = "1d"  # v1 ships daily only; enum exists so 1h/15m are additive
    H1 = "1h"


class SourceMapping(_Base):
    source: str  # "yfinance" | "stooq" | later "ccxt:binance"
    symbol: str  # source-native: "SAF.PA", "HG=F", "BTC/USDT"
    priority: int = 0  # lower tried first; next on SourceError


class Instrument(_Base):
    id: str  # canonical id used everywhere: "SAF_PA", "HG_F"
    name: str
    asset_class: AssetClass
    currency: str  # ISO-4217 ONLY. "GBp" is invalid — see price_scale
    calendar: str  # "XPAR" | "XLON" | "XNYS" | "CME" | "24x5" | "24x7"
    price_scale: float = 1.0  # multiply raw feed prices (0.01 for pence feeds)
    sources: list[SourceMapping]

    @field_validator("currency")
    @classmethod
    def _currency_is_iso4217(cls, v: str) -> str:
        if not _ISO4217_RE.match(v):
            raise ValueError(
                f"currency must be an ISO-4217 alphabetic code (3 uppercase letters); "
                f"got {v!r}. Pence feeds use currency: GBP with price_scale: 0.01."
            )
        return v

    @field_validator("sources")
    @classmethod
    def _at_least_one_source(cls, v: list[SourceMapping]) -> list[SourceMapping]:
        if not v:
            raise ValueError("instrument must declare at least one source mapping")
        return v


class Premise(_Base):
    id: str
    claim: str
    observable: str  # free text; enforced non-empty

    @field_validator("observable", "claim")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must be non-empty")
        return v


class ConditionKind(str, Enum):
    BUY = "BUY"
    KILL = "KILL"
    TRIM = "TRIM"
    REVIEW = "REVIEW"


class ConditionSpec(_Base):
    id: str
    kind: ConditionKind
    when: str  # DSL expression (§8); validated against the registry at load time
    action: str  # pre-registered instruction, sent verbatim in the alert
    resolution: Resolution = Resolution.D1
    freshness: str = "1d"  # max age of newest bar for eval to run
    cooldown: str = "7d"  # after firing, silent for this long
    repeat: bool = False  # re-arm after cooldown?

    @field_validator("freshness", "cooldown")
    @classmethod
    def _duration_shape(cls, v: str) -> str:
        if not _DURATION_RE.match(v):
            raise ValueError(f"duration must look like '1d', '12h' or '2w'; got {v!r}")
        return v

    @field_validator("when", "action")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must be non-empty")
        return v


class CatalystEvent(_Base):
    date: date
    event: str
    review: Literal["required", "optional"] = "required"


class StrategyState(str, Enum):
    RESEARCH = "research"
    WATCHING = "watching"
    TRANCHE_1 = "tranche_1"
    FULL = "full"
    TRIMMING = "trimming"
    EXITED = "exited"
    KILLED = "killed"


class StrategyManifest(_Base):
    id: str
    instruments: list[str]  # canonical ids; must exist in registry
    state: StrategyState
    thesis: str
    premises: list[Premise]
    conditions: list[ConditionSpec]
    catalysts: list[CatalystEvent] = []
    review_staleness_days: int = 90

    @field_validator("instruments")
    @classmethod
    def _at_least_one_instrument(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("strategy must reference at least one instrument")
        return v

    @model_validator(mode="after")
    def _require_kill_unless_research(self) -> StrategyManifest:
        if self.state != StrategyState.RESEARCH:
            has_kill = any(c.kind == ConditionKind.KILL for c in self.conditions)
            if not has_kill:
                raise ValueError(
                    f"strategy {self.id!r} is in state {self.state.value!r} and must define "
                    f"at least one KILL condition (only 'research' strategies may omit it)"
                )
        return self


class SeriesCadence(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class SeriesSourceMapping(_Base):
    source: str  # "fred" | "eia" | "cftc_cot"
    symbol: str
    priority: int = 0


class SeriesSpec(_Base):
    id: str
    name: str
    cadence: SeriesCadence = SeriesCadence.WEEKLY
    freshness_grace_days: int = 9
    sources: list[SeriesSourceMapping]

    @field_validator("sources")
    @classmethod
    def _at_least_one_source(cls, v: list[SeriesSourceMapping]) -> list[SeriesSourceMapping]:
        if not v:
            raise ValueError("series must declare at least one source mapping")
        return v
