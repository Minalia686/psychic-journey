from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.conditions.context import EvaluationContext
from engine.conditions.dsl import validate_expression
from engine.config import EngineConfig, load_config
from engine.evaluate import evaluate_all, load_registry_for_evaluate
from engine.registry import load_and_validate
from engine.series_ingest import ingest_all_series, load_series_data
from engine.sources.cftc_cot_source import CftcCotSource
from engine.store import series as seriesmod

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
FIXTURE_SERIES = FIXTURES / "series"


def _config(tmp_path: Path) -> EngineConfig:
    base = load_config(ROOT / "engine.yaml")
    return EngineConfig(
        data_dir=tmp_path / "data",
        raw_bars_dir=tmp_path / "data" / "raw_bars",
        bars_dir=tmp_path / "data" / "bars",
        db_path=tmp_path / "data" / "engine.db",
        instruments_path=FIXTURES / "instruments.yaml",
        strategies_dir=FIXTURES / "strategies",
        series_path=FIXTURES / "series.yaml",
        series_dir=tmp_path / "data" / "series",
        rate_limit_rpm=1000,
        calendars=base.calendars,
        continuous=base.continuous,
    )


def test_series_functions_validate_against_registry():
    registry = load_and_validate(
        FIXTURES / "instruments.yaml",
        FIXTURES / "strategies",
        FIXTURES / "series.yaml",
    )
    assert registry.ok, registry.errors
    parsed = validate_expression(
        "series_pctile('COT_HG_NET', 12) > 0.9",
        registry.registry.instruments,
        registry.registry.series,
    )
    assert parsed.series_ids == {"COT_HG_NET"}


def test_cftc_fixture_parses_net_position():
    source = CftcCotSource(fixture_root=FIXTURE_SERIES)
    from engine.models import SeriesSourceMapping

    mapping = SeriesSourceMapping(source="cftc_cot", symbol="COPPER", priority=0)
    start = datetime(2023, 1, 1, tzinfo=UTC)
    end = datetime(2024, 2, 1, tzinfo=UTC)
    df = source.fetch_series(mapping, start, end)
    assert len(df) == 15
    assert df["value"].iloc[-1] == pytest.approx(18500.0)


def test_series_pctile_end_to_end(tmp_path):
    config = _config(tmp_path)
    registry = load_registry_for_evaluate(config)
    results = ingest_all_series(registry, config, fixture_root=FIXTURE_SERIES)
    assert len(results) == 1
    assert results[0].ok
    assert results[0].rows_stored == 15

    series_data = load_series_data(registry, config.series_dir)
    ctx = EvaluationContext(
        registry.instruments,
        {},
        series=series_data,
        series_specs=registry.series,
    )
    pctile = ctx.series_pctile("COT_HG_NET", 12)
    assert pctile == pytest.approx(1.0)

    now = datetime(2024, 1, 10, 12, 0, tzinfo=UTC)
    eval_result = evaluate_all(registry, config, now=now, dry_run=True)
    fired = [o for o in eval_result.outcomes if o.fired]
    assert any(
        o.strategy_id == "cot-positioning-test" and o.condition_id == "cot_extreme_review"
        for o in fired
    )


def test_percentile_rank_helper():
    import pandas as pd

    values = pd.Series([1.0, 2.0, 3.0, 4.0])
    assert seriesmod.percentile_rank(values, 4.0) == 1.0
    assert seriesmod.percentile_rank(values, 2.5) == 0.5
