from __future__ import annotations

import pytest

from engine.conditions.dsl import DSLValidationError, validate_expression
from engine.models import Instrument


def _registry() -> dict[str, Instrument]:
    def inst(iid, ccy, ac="equity", cal="XPAR"):
        return Instrument(
            id=iid,
            name=iid,
            asset_class=ac,
            currency=ccy,
            calendar=cal,
            sources=[{"source": "yfinance", "symbol": iid}],
        )

    items = [
        inst("SAF_PA", "EUR"),
        inst("HG_F", "USD", ac="commodity_future", cal="CME"),
        inst("RR_L", "GBP", cal="XLON"),
        inst("EURUSD", "USD", ac="fx", cal="24x5"),
    ]
    return {i.id: i for i in items}


@pytest.mark.parametrize(
    "expr",
    [
        "close('SAF_PA') <= 306",
        "close('HG_F') / sma('HG_F', 200) < 0.9",
        "zscore('HG_F', 90) < -2 and volume('HG_F') > sma_volume('HG_F', 20)",
        "cross_below('RR_L', 9.80)",
        "ratio('HG_F', 'SAF_PA') < 0.5",
        "not (close('SAF_PA') > 400)",
    ],
)
def test_valid_expressions(expr):
    parsed = validate_expression(expr, _registry())
    assert parsed.instruments  # at least one instrument referenced


def test_in_ccy_resolves_via_registered_fx_pair():
    expr = "in_ccy('SAF_PA', 'USD') < 0.85 * max_n_ccy('SAF_PA', 'USD', 250)"
    parsed = validate_expression(expr, _registry())
    assert ("SAF_PA", "USD") in parsed.fx_requirements


def test_in_ccy_missing_fx_pair_is_rejected():
    # RR_L is GBP; converting to USD needs a GBPUSD pair which is absent.
    with pytest.raises(DSLValidationError) as exc:
        validate_expression("in_ccy('RR_L', 'USD') < 1", _registry())
    assert "FX pair" in str(exc.value)


def test_unknown_instrument_is_rejected():
    with pytest.raises(DSLValidationError) as exc:
        validate_expression("close('NOPE') <= 1", _registry())
    assert "unregistered instrument" in str(exc.value)


def test_unknown_function_is_rejected():
    with pytest.raises(DSLValidationError):
        validate_expression("frobnicate('SAF_PA')", _registry())


def test_wrong_arity_is_rejected():
    with pytest.raises(DSLValidationError):
        validate_expression("sma('SAF_PA')", _registry())


@pytest.mark.parametrize("name", ["series", "series_pctile", "event_field"])
def test_reserved_functions_are_rejected(name):
    with pytest.raises(DSLValidationError) as exc:
        validate_expression(f"{name}('SAF_PA') > 1", _registry())
    assert "reserved" in str(exc.value)


# --- Security surface (§8.1) ------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('x')",
        "().__class__.__mro__",
        "close.__globals__",
        "[x for x in ()]",
        "close('SAF_PA') if True else 1",  # conditional expr not whitelisted
        "lambda: 1",
    ],
)
def test_security_rejections(expr):
    with pytest.raises(DSLValidationError):
        validate_expression(expr, _registry())


def test_open_etc_passwd_rejected_as_unknown_instrument():
    # open() parses (it is a bar-value function) but '/etc/passwd' is not a
    # registered instrument id, so it must fail.
    with pytest.raises(DSLValidationError):
        validate_expression("open('/etc/passwd')", _registry())
