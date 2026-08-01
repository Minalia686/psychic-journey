"""Safe condition DSL parser and validator.

Boolean expressions over a whitelisted function registry. Expressions are parsed
with ``ast.parse(mode="eval")`` and validated by an explicit node-walk against a
whitelist. ``eval``/``exec``/``compile``-and-run are never used, anywhere.

M1 provides parse + validation; M4 adds evaluation via ``conditions/evaluator.py``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from engine.conditions.functions import FUNCTIONS, RESERVED, ArgKind

if TYPE_CHECKING:
    from engine.models import Instrument, SeriesSpec


class DSLValidationError(Exception):
    """Raised when a condition expression is not valid or not safe."""


# Whitelisted AST node types. Everything else is rejected at load time —
# especially Attribute, Subscript, Lambda, comprehensions, f-strings and walrus.
_ALLOWED_NODES: frozenset[type[ast.AST]] = frozenset(
    {
        ast.Expression,
        ast.BoolOp,
        ast.And,
        ast.Or,
        ast.UnaryOp,
        ast.Not,
        ast.USub,
        ast.BinOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.Compare,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
        ast.Eq,
        ast.NotEq,
        ast.Call,
        ast.Constant,
        ast.Name,
        ast.Load,
    }
)


@dataclass
class ParsedExpr:
    """Result of validating a DSL expression."""

    expression: str
    functions: set[str] = field(default_factory=set)
    instruments: set[str] = field(default_factory=set)
    series_ids: set[str] = field(default_factory=set)
    # (instrument_id, target_ccy) pairs that require an FX conversion.
    fx_requirements: list[tuple[str, str]] = field(default_factory=list)


class _Validator:
    def __init__(self) -> None:
        self.functions: set[str] = set()
        self.instruments: set[str] = set()
        self.series_ids: set[str] = set()
        self.fx_requirements: list[tuple[str, str]] = []

    def check(self, node: ast.AST) -> None:
        if type(node) not in _ALLOWED_NODES:
            raise DSLValidationError(f"disallowed syntax element: {type(node).__name__}")
        if isinstance(node, ast.Call):
            self._check_call(node)
            return
        if isinstance(node, ast.Name):
            # A Name reached during ordinary recursion is being used as a value.
            # Names are only legal as the target of a function call.
            raise DSLValidationError(
                f"bare name {node.id!r} is not allowed; only function calls are permitted"
            )
        if isinstance(node, ast.Constant):
            self._check_constant(node)
            return
        for child in ast.iter_child_nodes(node):
            self.check(child)

    @staticmethod
    def _check_constant(node: ast.Constant) -> None:
        value = node.value
        # bool is a subclass of int; reject it explicitly (not part of the grammar).
        if isinstance(value, bool) or type(value) not in (int, float, str):
            raise DSLValidationError(f"literal of type {type(value).__name__} is not allowed")

    def _check_call(self, node: ast.Call) -> None:
        func = node.func
        if not isinstance(func, ast.Name):
            raise DSLValidationError(
                "only direct function calls are allowed (no attribute or subscript access)"
            )
        name = func.id
        if name in RESERVED:
            raise DSLValidationError(
                f"function {name!r} is reserved and not yet implemented ({RESERVED[name]})"
            )
        if name not in FUNCTIONS:
            raise DSLValidationError(f"unknown function {name!r}")
        if node.keywords:
            raise DSLValidationError(f"function {name!r} does not accept keyword arguments")

        self.functions.add(name)
        spec = FUNCTIONS[name]
        if len(node.args) != len(spec.args):
            raise DSLValidationError(
                f"function {name!r} expects {len(spec.args)} argument(s), got {len(node.args)}"
            )

        instrument_arg: str | None = None
        ccy_arg: str | None = None
        for arg_node, kind in zip(node.args, spec.args, strict=True):
            if isinstance(arg_node, ast.Starred):
                raise DSLValidationError(f"function {name!r} does not accept *args")
            if kind in (ArgKind.INSTRUMENT, ArgKind.PAIR):
                value = self._const_str(arg_node, name, "instrument id")
                self.instruments.add(value)
                if kind == ArgKind.INSTRUMENT:
                    instrument_arg = value
            elif kind == ArgKind.SERIES:
                value = self._const_str(arg_node, name, "series id")
                self.series_ids.add(value)
            elif kind == ArgKind.CCY:
                ccy_arg = self._const_str(arg_node, name, "currency")
            elif kind == ArgKind.WINDOW:
                self._const_int(arg_node, name)
            elif kind == ArgKind.LEVEL:
                # A level may be any valid numeric sub-expression.
                self.check(arg_node)

        if instrument_arg is not None and ccy_arg is not None:
            self.fx_requirements.append((instrument_arg, ccy_arg))

    @staticmethod
    def _const_str(node: ast.AST, fn: str, what: str) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        raise DSLValidationError(f"{what} argument to {fn!r} must be a string literal")

    @staticmethod
    def _const_int(node: ast.AST, fn: str) -> int:
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            and not isinstance(node.value, bool)
        ):
            if node.value <= 0:
                raise DSLValidationError(f"window argument to {fn!r} must be a positive integer")
            return node.value
        raise DSLValidationError(f"window argument to {fn!r} must be an integer literal")


def _resolve_registry(
    parsed: ParsedExpr,
    instruments: dict[str, Instrument],
    series: dict[str, SeriesSpec] | None = None,
) -> list[str]:
    """Return human-readable errors for references that don't resolve."""
    errors: list[str] = []
    for inst_id in sorted(parsed.instruments):
        if inst_id not in instruments:
            errors.append(f"references unregistered instrument {inst_id!r}")

    if series is not None:
        for series_id in sorted(parsed.series_ids):
            if series_id not in series:
                errors.append(f"references unregistered series {series_id!r}")

    for inst_id, target_ccy in parsed.fx_requirements:
        inst = instruments.get(inst_id)
        if inst is None:
            continue  # already reported as unregistered above
        base = inst.currency
        if base == target_ccy:
            continue
        candidates = {f"{base}{target_ccy}", f"{target_ccy}{base}"}
        if not (candidates & instruments.keys()):
            errors.append(
                f"currency conversion of {inst_id!r} to {target_ccy!r} needs FX pair "
                f"{base}{target_ccy} (or {target_ccy}{base}); not found in registry"
            )
    return errors


def validate_expression(
    expr: str,
    instruments: dict[str, Instrument] | None = None,
    series: dict[str, SeriesSpec] | None = None,
) -> ParsedExpr:
    """Parse and validate a DSL expression.

    Raises ``DSLValidationError`` on any syntax, whitelist, function or argument
    error. If ``instruments`` is provided, also verifies that every referenced
    instrument id (and any FX pair required by currency conversion) is registered.
    """
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise DSLValidationError(f"could not parse expression {expr!r}: {exc.msg}") from exc

    validator = _Validator()
    validator.check(tree)
    parsed = ParsedExpr(
        expression=expr,
        functions=validator.functions,
        instruments=validator.instruments,
        series_ids=validator.series_ids,
        fx_requirements=validator.fx_requirements,
    )

    if instruments is not None:
        errors = _resolve_registry(parsed, instruments, series)
        if errors:
            raise DSLValidationError("; ".join(errors))

    return parsed
