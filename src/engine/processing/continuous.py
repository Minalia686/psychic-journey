"""Futures continuous-series builder (M7).

Stitches ordered contract bars into a back-adjusted continuous series.
"""

from __future__ import annotations

from typing import Literal

import pandas as pd

_BAR_COLUMNS = ("ts", "open", "high", "low", "close", "volume")


def build_continuous(
    contracts: list[str],
    roll_rule: str,
    adjust_method: Literal["ratio", "panama"] = "ratio",
    *,
    contract_bars: dict[str, pd.DataFrame] | None = None,
) -> pd.DataFrame:
    """Build a back-adjusted continuous futures series from contract symbols.

    Parameters
    ----------
    contracts:
        Ordered contract symbols (e.g. ``["HGZ24", "HGH25"]``).
    roll_rule:
        When to roll between contracts — ``"volume_switch"`` or ``"last_bar"``.
    adjust_method:
        Back-adjustment method — ``"ratio"`` or ``"panama"``.
    contract_bars:
        Pre-loaded OHLCV frames keyed by contract symbol (required for offline use).

    Returns
    -------
    pd.DataFrame
        Continuous OHLCV with UTC ``ts`` and a ``source`` column.
    """
    if not contracts:
        raise ValueError("contracts must be non-empty")
    if contract_bars is None:
        raise NotImplementedError(
            "build_continuous requires contract_bars until live contract fetch is wired"
        )

    bars_map: dict[str, pd.DataFrame] = {}
    for symbol in contracts:
        raw = contract_bars.get(symbol)
        if raw is None or raw.empty:
            raise ValueError(f"missing bar data for contract {symbol!r}")
        bars_map[symbol] = _prepare_contract(raw)

    stitched, roll_points = _stitch_contracts(contracts, bars_map, roll_rule)
    if adjust_method == "ratio":
        return _ratio_adjust(stitched, roll_points)
    if adjust_method == "panama":
        return _panama_adjust(stitched, roll_points)
    raise ValueError(f"unknown adjust_method {adjust_method!r}")


def _prepare_contract(df: pd.DataFrame) -> pd.DataFrame:
    out = df.loc[:, [c for c in _BAR_COLUMNS if c in df.columns]].copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    out = out.sort_values("ts").reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    return out.dropna(subset=["ts", "close"])


def _stitch_contracts(
    contracts: list[str],
    bars_map: dict[str, pd.DataFrame],
    roll_rule: str,
) -> tuple[pd.DataFrame, list[tuple[pd.Timestamp, float, float]]]:
    """Return stitched unadjusted bars and roll points (ts, old_close, new_close)."""
    active = bars_map[contracts[0]].copy()
    roll_points: list[tuple[pd.Timestamp, float, float]] = []

    for idx in range(len(contracts) - 1):
        current_sym = contracts[idx]
        next_sym = contracts[idx + 1]
        current = bars_map[current_sym]
        nxt = bars_map[next_sym]
        roll_ts = _roll_timestamp(current, nxt, roll_rule)
        old_close = float(current.loc[current["ts"] == roll_ts, "close"].iloc[0])
        new_close = float(nxt.loc[nxt["ts"] == roll_ts, "close"].iloc[0])
        roll_points.append((pd.Timestamp(roll_ts), old_close, new_close))

        tail = nxt[nxt["ts"] > roll_ts].copy()
        active = active[active["ts"] <= roll_ts]
        active = pd.concat([active, tail], ignore_index=True)

    active["source"] = "continuous"
    return active.sort_values("ts").reset_index(drop=True), roll_points


def _roll_timestamp(
    current: pd.DataFrame,
    nxt: pd.DataFrame,
    roll_rule: str,
) -> pd.Timestamp:
    overlap = pd.merge(
        current[["ts", "volume"]].rename(columns={"volume": "vol_cur"}),
        nxt[["ts", "close", "volume"]].rename(columns={"volume": "vol_nxt"}),
        on="ts",
        how="inner",
    )
    if roll_rule == "volume_switch" and not overlap.empty:
        switched = overlap[overlap["vol_nxt"] > overlap["vol_cur"]]
        if not switched.empty:
            return pd.Timestamp(switched["ts"].iloc[0])
    if roll_rule == "last_bar" or overlap.empty:
        return pd.Timestamp(current["ts"].iloc[-1])
    return pd.Timestamp(overlap["ts"].iloc[-1])


def _ratio_adjust(
    stitched: pd.DataFrame,
    roll_points: list[tuple[pd.Timestamp, float, float]],
) -> pd.DataFrame:
    out = stitched.copy()
    factor = 1.0
    for roll_ts, old_close, new_close in reversed(roll_points):
        if new_close == 0:
            continue
        factor *= old_close / new_close
        mask = out["ts"] < roll_ts
        for col in ("open", "high", "low", "close"):
            out.loc[mask, col] = out.loc[mask, col] * factor
    return out.sort_values("ts").reset_index(drop=True)


def _panama_adjust(
    stitched: pd.DataFrame,
    roll_points: list[tuple[pd.Timestamp, float, float]],
) -> pd.DataFrame:
    out = stitched.copy()
    shift = 0.0
    for roll_ts, old_close, new_close in reversed(roll_points):
        shift += old_close - new_close
        mask = out["ts"] < roll_ts
        for col in ("open", "high", "low", "close"):
            out.loc[mask, col] = out.loc[mask, col] + shift
    return out.sort_values("ts").reset_index(drop=True)
