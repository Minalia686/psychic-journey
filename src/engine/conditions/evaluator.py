"""Safe DSL evaluator — interprets a validated AST without eval/exec."""

from __future__ import annotations

import ast
import math
from typing import TYPE_CHECKING

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import DSLValidationError, validate_expression
from engine.conditions.functions import FUNCTIONS

if TYPE_CHECKING:
    from engine.models import Instrument


class DSLEvaluationError(Exception):
    """Raised when a validated expression cannot be evaluated."""


def evaluate_expression(
    expr: str,
    ctx: EvaluationContext,
    instruments: dict[str, Instrument] | None = None,
) -> bool | float:
    """Evaluate a DSL expression and return its value (bool for conditions)."""
    validate_expression(expr, instruments or ctx.instruments, ctx.series_specs or None)
    tree = ast.parse(expr, mode="eval")
    value = _eval_node(tree.body, ctx)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return value
        return float(value)
    raise DSLEvaluationError(f"expression {expr!r} did not evaluate to a number or bool")


def _eval_node(node: ast.AST, ctx: EvaluationContext):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, ctx)
        if isinstance(node.op, ast.Not):
            return not bool(operand)
        if isinstance(node.op, ast.USub):
            return -float(operand)
        raise DSLValidationError(f"unsupported unary operator: {type(node.op).__name__}")
    if isinstance(node, ast.BinOp):
        left = float(_eval_node(node.left, ctx))
        right = float(_eval_node(node.right, ctx))
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        raise DSLValidationError(f"unsupported binary operator: {type(node.op).__name__}")
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_node(v, ctx)) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(bool(_eval_node(v, ctx)) for v in node.values)
        raise DSLValidationError(f"unsupported boolean operator: {type(node.op).__name__}")
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, ctx)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = _eval_node(comparator, ctx)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        return _eval_call(node, ctx)
    if isinstance(node, ast.Name):
        raise DSLValidationError(f"bare name {node.id!r} is not allowed")
    raise DSLValidationError(f"disallowed syntax element: {type(node).__name__}")


def _compare(op: ast.cmpop, left, right) -> bool:
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Gt):
        return left > right
    if isinstance(op, ast.GtE):
        return left >= right
    if isinstance(op, ast.Eq):
        return left == right
    if isinstance(op, ast.NotEq):
        return left != right
    raise DSLValidationError(f"unsupported comparison: {type(op).__name__}")


def _eval_call(node: ast.Call, ctx: EvaluationContext):
    if not isinstance(node.func, ast.Name):
        raise DSLValidationError("only direct function calls are allowed")
    name = node.func.id
    if name not in FUNCTIONS:
        raise DSLValidationError(f"unknown function {name!r}")
    args = [_eval_node(arg, ctx) for arg in node.args]
    return _dispatch(ctx, name, args)


def _dispatch(ctx: EvaluationContext, name: str, args: list) -> float | bool:
    if name == "close":
        return ctx.close(str(args[0]))
    if name == "open":
        return ctx.open(str(args[0]))
    if name == "high":
        return ctx.high(str(args[0]))
    if name == "low":
        return ctx.low(str(args[0]))
    if name == "volume":
        return ctx.volume(str(args[0]))
    if name == "sma":
        return ctx.sma(str(args[0]), int(args[1]))
    if name == "ema":
        return ctx.ema(str(args[0]), int(args[1]))
    if name == "zscore":
        return ctx.zscore(str(args[0]), int(args[1]))
    if name == "pct_change":
        return ctx.pct_change(str(args[0]), int(args[1]))
    if name == "atr":
        return ctx.atr(str(args[0]), int(args[1]))
    if name == "min_n":
        return ctx.min_n(str(args[0]), int(args[1]))
    if name == "max_n":
        return ctx.max_n(str(args[0]), int(args[1]))
    if name == "sma_volume":
        return ctx.sma_volume(str(args[0]), int(args[1]))
    if name == "ratio":
        return ctx.ratio(str(args[0]), str(args[1]))
    if name == "spread":
        return ctx.spread(str(args[0]), str(args[1]))
    if name == "fx":
        return ctx.fx(str(args[0]))
    if name == "in_ccy":
        return ctx.in_ccy(str(args[0]), str(args[1]))
    if name == "max_n_ccy":
        return ctx.max_n_ccy(str(args[0]), str(args[1]), int(args[2]))
    if name == "cross_below":
        return ctx.cross_below(str(args[0]), float(args[1]))
    if name == "cross_above":
        return ctx.cross_above(str(args[0]), float(args[1]))
    if name == "series":
        return ctx.series_value(str(args[0]))
    if name == "series_pctile":
        return ctx.series_pctile(str(args[0]), int(args[1]))
    raise DSLValidationError(f"unknown function {name!r}")
