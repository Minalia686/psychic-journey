"""Load and validate the instrument registry and strategy manifests.

Validation fails hard: rather than half-loading, the engine collects *every*
error and refuses to start if any exist (an engine running 3 of 5 strategies is
worse than one that refuses to start). Errors covered here:

* malformed YAML / schema violations (via pydantic)
* duplicate instrument or strategy ids
* strategy references to unknown instruments
* condition DSL that does not parse or violates the whitelist
* condition DSL referencing unregistered instruments (incl. FX pairs for in_ccy)
* missing KILL condition on any non-research manifest (enforced by the model)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from engine.conditions.dsl import DSLValidationError, validate_expression
from engine.models import Instrument, SeriesSpec, StrategyManifest


@dataclass
class Registry:
    instruments: dict[str, Instrument] = field(default_factory=dict)
    strategies: dict[str, StrategyManifest] = field(default_factory=dict)
    series: dict[str, SeriesSpec] = field(default_factory=dict)


@dataclass
class ValidationResult:
    registry: Registry
    errors: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors


def _format_validation_error(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err["loc"]) or "<root>"
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts)


def _load_yaml(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_instruments(path: Path) -> tuple[dict[str, Instrument], list[str]]:
    errors: list[str] = []
    instruments: dict[str, Instrument] = {}

    if not path.exists():
        return instruments, [f"instruments file not found: {path}"]

    try:
        data = _load_yaml(path)
    except yaml.YAMLError as exc:
        return instruments, [f"{path}: invalid YAML: {exc}"]

    if isinstance(data, dict) and "instruments" in data:
        raw_list = data["instruments"]
    else:
        raw_list = data

    if raw_list is None:
        raw_list = []
    if not isinstance(raw_list, list):
        return instruments, [f"{path}: expected a list of instruments"]

    for idx, entry in enumerate(raw_list):
        if not isinstance(entry, dict):
            errors.append(f"{path}[{idx}]: instrument entry must be a mapping")
            continue
        try:
            inst = Instrument(**entry)
        except ValidationError as exc:
            ref = entry.get("id", f"index {idx}")
            errors.append(f"{path}: instrument {ref}: {_format_validation_error(exc)}")
            continue
        if inst.id in instruments:
            errors.append(f"{path}: duplicate instrument id {inst.id!r}")
            continue
        instruments[inst.id] = inst

    return instruments, errors


def load_series(path: Path) -> tuple[dict[str, SeriesSpec], list[str]]:
    errors: list[str] = []
    series: dict[str, SeriesSpec] = {}

    if not path.exists():
        return series, []

    try:
        data = _load_yaml(path)
    except yaml.YAMLError as exc:
        return series, [f"{path}: invalid YAML: {exc}"]

    if isinstance(data, dict) and "series" in data:
        raw_list = data["series"]
    else:
        raw_list = data

    if raw_list is None:
        raw_list = []
    if not isinstance(raw_list, list):
        return series, [f"{path}: expected a list of series"]

    for idx, entry in enumerate(raw_list):
        if not isinstance(entry, dict):
            errors.append(f"{path}[{idx}]: series entry must be a mapping")
            continue
        try:
            spec = SeriesSpec(**entry)
        except ValidationError as exc:
            ref = entry.get("id", f"index {idx}")
            errors.append(f"{path}: series {ref}: {_format_validation_error(exc)}")
            continue
        if spec.id in series:
            errors.append(f"{path}: duplicate series id {spec.id!r}")
            continue
        series[spec.id] = spec

    return series, errors


def load_strategies(directory: Path) -> tuple[dict[str, StrategyManifest], list[str]]:
    errors: list[str] = []
    strategies: dict[str, StrategyManifest] = {}

    if not directory.exists():
        return strategies, [f"strategies directory not found: {directory}"]

    files = sorted(p for p in directory.iterdir() if p.suffix in {".yaml", ".yml"})
    for path in files:
        try:
            data = _load_yaml(path)
        except yaml.YAMLError as exc:
            errors.append(f"{path}: invalid YAML: {exc}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{path}: expected a strategy mapping")
            continue
        try:
            manifest = StrategyManifest(**data)
        except ValidationError as exc:
            errors.append(f"{path}: {_format_validation_error(exc)}")
            continue
        if manifest.id in strategies:
            errors.append(f"{path}: duplicate strategy id {manifest.id!r}")
            continue
        strategies[manifest.id] = manifest

    return strategies, errors


def _validate_cross_references(registry: Registry) -> list[str]:
    errors: list[str] = []
    for strategy in registry.strategies.values():
        for inst_id in strategy.instruments:
            if inst_id not in registry.instruments:
                errors.append(f"strategy {strategy.id!r} references unknown instrument {inst_id!r}")
        for cond in strategy.conditions:
            try:
                validate_expression(
                    cond.when,
                    registry.instruments,
                    registry.series,
                )
            except DSLValidationError as exc:
                errors.append(f"strategy {strategy.id!r} condition {cond.id!r}: {exc}")
    return errors


def load_and_validate(
    instruments_path: Path,
    strategies_dir: Path,
    series_path: Path | None = None,
) -> ValidationResult:
    """Load the full registry and return all validation errors (empty == valid)."""
    instruments, inst_errors = load_instruments(instruments_path)
    strategies, strat_errors = load_strategies(strategies_dir)
    series, series_errors = ({}, [])
    if series_path is not None:
        series, series_errors = load_series(series_path)
    registry = Registry(instruments=instruments, strategies=strategies, series=series)
    errors = [
        *inst_errors,
        *strat_errors,
        *series_errors,
        *_validate_cross_references(registry),
    ]
    return ValidationResult(registry=registry, errors=errors)
