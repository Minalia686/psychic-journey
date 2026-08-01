"""Typer CLI. M1 ships ``engine validate``; M2 adds ingest and backfill; M3 adds process."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
import yaml

from engine.config import load_config
from engine.evaluate import evaluate_all, load_registry_for_evaluate
from engine.ingest import backfill_instrument, ingest_all, load_registry_for_ingest
from engine.process import load_registry_for_process, process_all
from engine.registry import load_and_validate, load_instruments
from engine.scheduler import (
    run_catalyst_check_once,
    run_digest_once,
    run_foreground,
    run_hygiene_once,
)
from engine.series_ingest import ingest_all_series
from engine.simulate import parse_price_spec, simulate_strategy
from engine.status import build_status_report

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


def _config_paths(config: Path) -> tuple[Path, Path, Path]:
    """Resolve registry paths from engine.yaml, with fallbacks."""
    instruments = _DEFAULT_INSTRUMENTS
    strategies = _DEFAULT_STRATEGIES
    series = Path("series.yaml")
    if config.exists():
        data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
        paths = data.get("paths", {}) if isinstance(data, dict) else {}
        instruments = Path(paths.get("instruments", instruments))
        strategies = Path(paths.get("strategies_dir", strategies))
        series = Path(paths.get("series", series))
    return instruments, strategies, series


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
    cfg_instruments, cfg_strategies, cfg_series = _config_paths(config)
    instruments_path = instruments or cfg_instruments
    strategies_dir = strategies or cfg_strategies
    series_path = cfg_series

    result = load_and_validate(instruments_path, strategies_dir, series_path)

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


@app.command()
def ingest(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
    fixtures: Annotated[
        Path | None,
        typer.Option("--fixtures", help="Offline fixture root (fixtures/bars parent)."),
    ] = None,
) -> None:
    """Incrementally ingest bars for all instruments in the registry."""
    cfg = load_config(config)
    if instruments is not None:
        cfg = replace(cfg, instruments_path=instruments)

    registry = load_registry_for_ingest(cfg)
    fixture_root = fixtures
    results = ingest_all(registry, cfg, fixture_root=fixture_root)

    failures = [r for r in results if not r.ok]
    for result in results:
        if result.ok:
            typer.echo(
                f"{result.instrument_id}: {result.rows_fetched} fetched, "
                f"{result.rows_stored} new rows via {result.source}"
            )
        else:
            typer.secho(
                f"{result.instrument_id}: FAILED ({result.error})",
                fg=typer.colors.RED,
                err=True,
            )

    if failures:
        raise typer.Exit(code=1)


@app.command("ingest-series")
def ingest_series_cmd(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    fixtures: Annotated[
        Path | None,
        typer.Option("--fixtures", help="Offline fixture root (fixtures/series parent)."),
    ] = None,
) -> None:
    """Incrementally ingest macro/positioning series from the series registry."""
    cfg = load_config(config)
    registry = load_registry_for_evaluate(cfg)
    fixture_root = fixtures
    results = ingest_all_series(registry, cfg, fixture_root=fixture_root)

    failures = [r for r in results if not r.ok]
    for result in results:
        if result.ok:
            typer.echo(
                f"{result.series_id}: {result.rows_fetched} fetched, "
                f"{result.rows_stored} new rows via {result.source}"
            )
        else:
            typer.secho(
                f"{result.series_id}: FAILED ({result.error})",
                fg=typer.colors.RED,
                err=True,
            )

    if failures:
        raise typer.Exit(code=1)


@app.command()
def backfill(
    instrument: Annotated[str, typer.Option("--instrument", help="Canonical instrument id.")],
    start: Annotated[str, typer.Option("--start", help="Backfill start date (YYYY-MM-DD).")],
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
    fixtures: Annotated[
        Path | None,
        typer.Option("--fixtures", help="Offline fixture root (fixtures/bars parent)."),
    ] = None,
) -> None:
    """Full-history fetch for a single instrument from ``--start`` to now."""
    cfg = load_config(config)
    if instruments is not None:
        cfg = replace(cfg, instruments_path=instruments)

    inst_map, errors = load_instruments(cfg.instruments_path)
    if errors:
        typer.secho("Invalid instruments registry:", fg=typer.colors.RED, err=True)
        for error in errors:
            typer.secho(f"  - {error}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if instrument not in inst_map:
        typer.secho(f"Unknown instrument id: {instrument!r}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    try:
        start_dt = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        typer.secho("--start must be YYYY-MM-DD", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from None

    result = backfill_instrument(
        inst_map[instrument],
        cfg,
        start=start_dt,
        fixture_root=fixtures,
    )
    if not result.ok:
        typer.secho(f"Backfill failed: {result.error}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    typer.echo(
        f"{result.instrument_id}: {result.rows_fetched} fetched, "
        f"{result.rows_stored} new rows via {result.source}"
    )


@app.command()
def process(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
) -> None:
    """Canonicalize raw bars (scale, tz, quality flags) for all instruments."""
    cfg = load_config(config)
    if instruments is not None:
        cfg = replace(cfg, instruments_path=instruments)

    registry = load_registry_for_process(cfg)
    results = process_all(registry, cfg)

    failures = [r for r in results if not r.ok]
    for result in results:
        flags = []
        if result.stale:
            flags.append("stale")
        if result.gap_count:
            flags.append(f"gaps={result.gap_count}")
        if result.scale_suspect:
            flags.append("SCALE_SUSPECT")
        flag_txt = f" [{', '.join(flags)}]" if flags else ""
        if result.ok:
            typer.echo(
                f"{result.instrument_id}: {result.rows_in} raw -> "
                f"{result.rows_out} canonical rows{flag_txt}"
            )
        else:
            typer.secho(
                f"{result.instrument_id}: FAILED{flag_txt}",
                fg=typer.colors.RED,
                err=True,
            )

    if failures:
        raise typer.Exit(code=1)


@app.command(name="evaluate")
def evaluate_cmd(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
    strategies: Annotated[
        Path | None,
        typer.Option("--strategies", help="Path to strategies/ directory (overrides engine.yaml)."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Evaluate without writing alerts or state."),
    ] = False,
) -> None:
    """Process conditions and fire alerts (or print results in dry-run mode)."""
    cfg = load_config(config)
    if instruments is not None:
        cfg = replace(cfg, instruments_path=instruments)
    if strategies is not None:
        cfg = replace(cfg, strategies_dir=strategies)

    registry = load_registry_for_evaluate(cfg)
    result = evaluate_all(registry, cfg, dry_run=dry_run, dispatch=not dry_run)

    for outcome in result.outcomes:
        if outcome.fired:
            strategy = registry.strategies[outcome.strategy_id]
            condition = next(c for c in strategy.conditions if c.id == outcome.condition_id)
            typer.secho(
                f"FIRED {strategy.id}/{condition.id} (alert {outcome.alert_id})",
                fg=typer.colors.GREEN,
            )
        elif outcome.skip_reason and dry_run:
            typer.echo(
                f"{outcome.strategy_id}/{outcome.condition_id}: skipped ({outcome.skip_reason})"
            )

    typer.echo(f"Done: {result.alerts_fired} alert(s) fired.")


@app.command()
def status(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
    strategies: Annotated[
        Path | None,
        typer.Option("--strategies", help="Path to strategies/ directory (overrides engine.yaml)."),
    ] = None,
) -> None:
    """Show a compact table of strategy state, nearest trigger and freshness."""
    cfg = load_config(config)
    if instruments is not None:
        cfg = replace(cfg, instruments_path=instruments)
    if strategies is not None:
        cfg = replace(cfg, strategies_dir=strategies)
    typer.echo(build_status_report(cfg))


@app.command()
def simulate(
    strategy: Annotated[str, typer.Option("--strategy", help="Strategy id to simulate.")],
    price: Annotated[
        str,
        typer.Option("--price", help='Injected prices, e.g. "SAF_PA=305".'),
    ],
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    instruments: Annotated[
        Path | None,
        typer.Option("--instruments", help="Path to instruments.yaml (overrides engine.yaml)."),
    ] = None,
    strategies: Annotated[
        Path | None,
        typer.Option("--strategies", help="Path to strategies/ directory (overrides engine.yaml)."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print formatted alerts without Telegram delivery."),
    ] = True,
) -> None:
    """Inject a synthetic price and test alert formatting end-to-end."""
    cfg = load_config(config)
    if instruments is not None:
        cfg = replace(cfg, instruments_path=instruments)
    if strategies is not None:
        cfg = replace(cfg, strategies_dir=strategies)

    try:
        prices = parse_price_spec(price)
        result = simulate_strategy(strategy, prices, cfg, dry_run=dry_run)
    except (ValueError, KeyError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from None

    if not result.messages:
        typer.echo("No conditions triggered.")
        raise typer.Exit(code=0)

    typer.echo(f"Triggered: {', '.join(result.triggered)}")


@app.command()
def run(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
) -> None:
    """Start the foreground scheduler (hourly pipeline)."""
    cfg = load_config(config)
    typer.echo("Starting scheduler (hourly pipeline). Ctrl+C to stop.")
    run_foreground(cfg)


@app.command("catalyst-check")
def catalyst_check_cmd(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print catalyst messages without sending."),
    ] = False,
) -> None:
    """Run the daily catalyst check once (T-3 warn, T+1 review prompt)."""
    cfg = load_config(config)
    result = run_catalyst_check_once(cfg, dry_run=dry_run)
    typer.echo(
        f"Done: {result.warnings_sent} warning(s), {result.review_prompts_sent} review prompt(s)."
    )


@app.command()
def hygiene(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print hygiene nudges without sending."),
    ] = False,
) -> None:
    """Run weekly hygiene nudges once."""
    cfg = load_config(config)
    result = run_hygiene_once(cfg, dry_run=dry_run)
    typer.echo(f"Done: {result.nudges_sent} nudge(s) sent.")


@app.command()
def digest(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to engine.yaml runtime config."),
    ] = _DEFAULT_CONFIG,
    send: Annotated[
        bool,
        typer.Option("--send", help="Send digest via Telegram (default: print only)."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="With --send, print instead of Telegram."),
    ] = False,
) -> None:
    """Build (and optionally send) the weekly strategy digest."""
    cfg = load_config(config)
    text = run_digest_once(cfg, send=send, dry_run=dry_run)
    if not send:
        typer.echo(text)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
