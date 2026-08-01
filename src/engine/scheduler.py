"""APScheduler job wiring (§9)."""

from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from engine.config import EngineConfig
from engine.pipeline import run_pipeline


def create_scheduler(config: EngineConfig) -> BlockingScheduler:
    """Build a blocking scheduler with the hourly pipeline job."""
    scheduler = BlockingScheduler()

    def _pipeline_job() -> None:
        run_pipeline(config)

    scheduler.add_job(
        _pipeline_job,
        IntervalTrigger(hours=1),
        id="pipeline",
        replace_existing=True,
    )
    return scheduler


def run_foreground(config: EngineConfig) -> None:
    """Start the scheduler in the foreground (systemd-friendly)."""
    scheduler = create_scheduler(config)
    scheduler.start()
