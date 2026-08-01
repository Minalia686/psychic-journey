"""Typer CLI. M1 ships ``engine validate``; further commands land in later milestones."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
import yaml

from engine.registry import load_and_validate

app = typer.Typer(
    add_completion=False,
    help="Strategy Engine — multi-asset discretionary decision engine.",
)

_DEFAULT_CONFIG = Path("engine.yaml")
_DEFAULT_INSTRUMENTS = Path("instruments.yaml")
_DEFAULT_STRATEGIES = Path("strategies")


@app.callback()
def _root() -> None:
    """Strategy Engine command group (keeps subcommands named as more are added)."""


def _config_paths(config: Path) -> tuple[Path, Path]:
    """Resolve (instruments_path, strategies_dir) from engine.yaml, with fallbacks."""
    instruments = _DEFAULT_INSTRUMENTS
    strategies = _DEFAULT_STRATEGIES
    if config.exists():
        data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
        paths = data.get("paths", {}) if isinstance(data, dict) else {}
        instruments = Path(paths.get("instruments", instruments))
        strategies = Path(paths.get("strategies_dir", strategies))
    return instruments, strategies


@app.command()
def validate(
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
    strategies: Annotated[
        Path | None,
        typer.Option("--strategies", help="Path to strategies/ directory (overrides engine.yaml)."),
    ] = None,
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
) -> None:
    """Validate instruments.yaml and strategies/ (schema + DSL). Exit nonzero on any error."""
    cfg_instruments, cfg_strategies = _config_paths(config)
    instruments_path = instruments or cfg_instruments
    strategies_dir = strategies or cfg_strategies

    result = load_and_validate(instruments_path, strategies_dir)

    if result.ok:
        typer.echo(
            f"OK: {len(result.registry.instruments)} instrument(s) and "
            f"{len(result.registry.strategies)} strategy(ies) valid."
        )
        return

    typer.secho("Validation failed:", fg=typer.colors.RED, err=True)
    for error in result.errors:
        typer.secho(f"  - {error}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
