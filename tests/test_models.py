from __future__ import annotations

import pytest
from pydantic import ValidationError

from engine.models import (
    ConditionKind,
    ConditionSpec,
    Instrument,
    Premise,
    StrategyManifest,
    StrategyState,
)


def _instrument(**overrides) -> Instrument:
    base = dict(
        id="SAF_PA",
        name="Safran SA",
        asset_class="equity",
        currency="EUR",
        calendar="XPAR",
        sources=[{"source": "yfinance", "symbol": "SAF.PA", "priority": 0}],
    )
    base.update(overrides)
    return Instrument(**base)


def test_valid_instrument():
    inst = _instrument()
    assert inst.id == "SAF_PA"
    assert inst.price_scale == 1.0


def test_pence_instrument_uses_price_scale():
    inst = _instrument(id="RR_L", currency="GBP", price_scale=0.01, calendar="XLON")
    assert inst.currency == "GBP"
    assert inst.price_scale == 0.01


def test_gbp_pence_code_is_rejected():
    with pytest.raises(ValidationError):
        _instrument(currency="GBp")


def test_currency_must_be_three_letters():
    with pytest.raises(ValidationError):
        _instrument(currency="EURO")


def test_instrument_requires_a_source():
    with pytest.raises(ValidationError):
        _instrument(sources=[])


def test_premise_observable_must_be_non_empty():
    with pytest.raises(ValidationError):
        Premise(id="p", claim="c", observable="   ")


def _condition(kind: str) -> dict:
    return dict(id=f"c_{kind}", kind=kind, when="close('SAF_PA') <= 1", action="do")


def _manifest(**overrides) -> StrategyManifest:
    base = dict(
        id="s1",
        instruments=["SAF_PA"],
        state="watching",
        thesis="t",
        premises=[{"id": "p1", "claim": "c", "observable": "o"}],
        conditions=[_condition("KILL")],
    )
    base.update(overrides)
    return StrategyManifest(**base)


def test_manifest_requires_kill_when_not_research():
    with pytest.raises(ValidationError):
        _manifest(conditions=[_condition("BUY")])


def test_research_manifest_may_omit_kill():
    manifest = _manifest(state="research", conditions=[_condition("BUY")])
    assert manifest.state == StrategyState.RESEARCH


def test_manifest_with_kill_is_valid():
    manifest = _manifest()
    assert any(c.kind == ConditionKind.KILL for c in manifest.conditions)


def test_condition_bad_duration_is_rejected():
    with pytest.raises(ValidationError):
        ConditionSpec(id="c", kind="BUY", when="close('X') <= 1", action="a", cooldown="soon")
