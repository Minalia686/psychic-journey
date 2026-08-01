"""APScheduler job wiring (§9)."""

from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from engine.catalysts import run_catalyst_check
from engine.config import EngineConfig
from engine.digest import load_registry_for_digest, send_digest
from engine.evaluate import load_registry_for_evaluate
from engine.hygiene import run_hygiene
from engine.notify.telegram import build_sender
from engine.pipeline import run_pipeline
from engine.store import db as dbmod


def create_scheduler(config: EngineConfig) -> BlockingScheduler:
    """Build a blocking scheduler with pipeline, catalyst, hygiene and digest jobs."""
    scheduler = BlockingScheduler()

    def _pipeline_job() -> None:
        run_pipeline(config)

    def _catalyst_job() -> None:
        run_catalyst_check_once(config)

    def _hygiene_job() -> None:
        run_hygiene_once(config)

    def _digest_job() -> None:
        run_digest_once(config, send=True)

    scheduler.add_job(
        _pipeline_job,
        IntervalTrigger(hours=1),
        id="pipeline",
        replace_existing=True,
    )
    scheduler.add_job(
        _catalyst_job,
        CronTrigger(hour=8, minute=0, timezone="Europe/Budapest"),
        id="catalyst_check",
        replace_existing=True,
    )
    scheduler.add_job(
        _hygiene_job,
        CronTrigger(day_of_week="mon", hour=9, minute=0, timezone="UTC"),
        id="hygiene",
        replace_existing=True,
    )
    scheduler.add_job(
        _digest_job,
        CronTrigger(day_of_week="sun", hour=17, minute=0, timezone="UTC"),
        id="digest",
        replace_existing=True,
    )
    return scheduler


def run_foreground(config: EngineConfig) -> None:
    """Start the scheduler in the foreground (systemd-friendly)."""
    scheduler = create_scheduler(config)
    scheduler.start()


def run_catalyst_check_once(
    config: EngineConfig,
    *,
    dry_run: bool = False,
    now=None,
):
    registry = load_registry_for_evaluate(config)
    conn = dbmod.init_db(config.db_path)
    sender = build_sender(dry_run=dry_run)
    try:
        return run_catalyst_check(conn, registry, config, sender, now=now)
    finally:
        conn.close()


def run_hygiene_once(
    config: EngineConfig,
    *,
    dry_run: bool = False,
    now=None,
):
    registry = load_registry_for_evaluate(config)
    conn = dbmod.init_db(config.db_path)
    sender = build_sender(dry_run=dry_run)
    try:
        return run_hygiene(conn, registry, config, sender, now=now)
    finally:
        conn.close()


def run_digest_once(
    config: EngineConfig,
    *,
    send: bool = False,
    dry_run: bool = False,
    now=None,
) -> str:
    from engine.digest import build_digest

    registry = load_registry_for_digest(config)
    if not send:
        return build_digest(registry, config, now=now)
    sender = build_sender(dry_run=dry_run)
    return send_digest(registry, config, sender, now=now)
