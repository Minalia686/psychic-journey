"""Futures continuous-series builder (M7 implementation).

v1 uses exchange front-month tickers as-is; roll-gap repair lands in M7.
"""

from __future__ import annotations

from typing import Any, Literal


def build_continuous(
    contracts: list[str],
    roll_rule: str,
    adjust_method: Literal["ratio", "panama"] = "ratio",
) -> Any:
    """Build a back-adjusted continuous futures series from contract symbols.

    Parameters
    ----------
    contracts:
        Ordered contract symbols (e.g. ``["HGZ24", "HGH25"]``).
    roll_rule:
        Calendar rule describing when to roll (e.g. ``"volume_switch"``).
    adjust_method:
        Back-adjustment method — ``"ratio"`` or ``"panama"``.

    Raises
    ------
    NotImplementedError
        Stub until milestone M7.
    """
    raise NotImplementedError(
        "build_continuous is not implemented until milestone M7; "
        "v1 uses front-month tickers (e.g. HG=F) with roll artifacts accepted."
    )
