import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any, TextIO

from celery import Celery, signals
from celery.apps import worker as celery_worker
from celery.platforms import current_process
from celery.schedules import crontab
from celery.utils.log import get_multiprocessing_logger

from bwd.apps.bootstrap import (
    build_collector,
    build_discussion_runner,
    build_evaluation,
    build_kb,
    build_migrations,
    build_proposals,
    build_workbench,
)
from bwd.domains.collector.facade import SYNC_BA_JOB, SYNC_MR_JOB, Collector
from bwd.domains.evaluation.facade import Evaluation
from bwd.domains.kb.facade import WikiMigrations
from bwd.domains.workbench.facade import DiscussionRunner
from bwd.kernel.db import create_db_engine
from bwd.kernel.logging import JsonFormatter, configure_logging, json_handler, request_id
from bwd.kernel.settings import Settings

settings = Settings()
log = logging.getLogger(__name__)


def configure_pool_logging(_: Celery) -> None:
    # Celery reapplies app fixups when Billiard unpickles the app in a spawned
    # child. This precedes task module imports, multiprocessing logs, and worker_process_init.
    configure_logging(settings.log_level)
    pool_logger = get_multiprocessing_logger()
    pool_logger.handlers[:] = [json_handler()]
    pool_logger.setLevel(settings.log_level)
    pool_logger.propagate = False


app = Celery(
    "bwd", broker=settings.redis_dsn, fixups=[*Celery.builtin_fixups, configure_pool_logging]
)
app.conf.beat_schedule = {
    "workbench.run_weekly_pipeline": {
        "task": "workbench.run_weekly_pipeline",
        "schedule": crontab(day_of_week="monday", hour=2, minute=0),
    },
    "workbench.discussions.scan": {
        "task": "workbench.discussions.scan",
        "schedule": 15.0,
        "options": {"queue": settings.discussion_queue},
    },
    "evaluation.refresh_pending": {"task": "evaluation.refresh_pending", "schedule": 60.0},
    "evaluation.scan_archived": {"task": "evaluation.scan_archived", "schedule": 300.0},
    "kb.wiki.scan": {"task": "kb.wiki.scan", "schedule": 10.0},
    SYNC_BA_JOB: {"task": SYNC_BA_JOB, "schedule": 300.0},
    SYNC_MR_JOB: {"task": SYNC_MR_JOB, "schedule": 86400.0},
}


@cache
def discussion_runner() -> DiscussionRunner:
    return build_discussion_runner(settings)


def _run_discussion(thread_id: str) -> None:
    discussion_runner().run(thread_id)


run_discussion = app.task(
    name="workbench.discussions.run", ignore_result=True, acks_late=True, reject_on_worker_lost=True
)(_run_discussion)


def _scan_discussions() -> None:
    for thread_id in discussion_runner().pending():
        run_discussion.apply_async(args=(thread_id,), queue=settings.discussion_queue)


scan_discussions = app.task(name="workbench.discussions.scan", ignore_result=True)(
    _scan_discussions
)


def resume_discussions(**kwargs: Any) -> None:
    scan_discussions.apply_async(queue=settings.discussion_queue)


signals.worker_ready.connect(resume_discussions)


def _run_weekly_pipeline(week_key: str | None = None) -> None:
    # Monday's scheduled job processes the last completed UTC week.
    week = week_key or (datetime.now(UTC) - timedelta(weeks=1)).strftime("%G-W%V")
    engine = create_db_engine(settings)
    try:
        board = build_workbench(settings, engine=engine)
        queue = build_proposals(settings, engine=engine)
        failures = []
        for skill_id in board.active_skills():
            try:
                board.run_week(week, skill_id)
                queue.generate(week, skill_id=skill_id)
            except Exception as exc:
                failures.append(f"{skill_id} ({type(exc).__name__})")
        if failures:
            raise RuntimeError(f"Weekly pipeline {week} failed for: {', '.join(failures)}")
    finally:
        engine.dispose()


run_weekly_pipeline = app.task(
    name="workbench.run_weekly_pipeline", ignore_result=True, acks_late=True
)(_run_weekly_pipeline)


@cache
def get_collector() -> Collector:
    # Construct DB pools and storage clients in the worker child.
    return build_collector(settings)


def _run_sync(task: Any) -> int:
    job = task.name
    token = request_id.set(task.request.id or "-")
    try:
        collector = get_collector()
        return collector.sync_ba() if job == SYNC_BA_JOB else collector.sync_mr_backfill()
    except Exception as exc:
        # Celery serializes exceptions. Keep private SQL parameters and refs out of logs.
        raise RuntimeError(f"{job} failed ({type(exc).__name__})") from None
    finally:
        request_id.reset(token)


_TASK_OPTIONS = dict(
    bind=True,
    acks_late=True,
    ignore_result=True,
    autoretry_for=(RuntimeError,),
    retry_backoff=True,
    max_retries=3,
)


sync_ba = app.task(name=SYNC_BA_JOB, **_TASK_OPTIONS)(_run_sync)
sync_mr_backfill = app.task(name=SYNC_MR_JOB, **_TASK_OPTIONS)(_run_sync)


@cache
def get_evaluation() -> Evaluation:
    return build_evaluation(settings)


def _refresh_pending() -> None:
    get_evaluation().refresh_pending()


refresh_pending = app.task(name="evaluation.refresh_pending", ignore_result=True)(_refresh_pending)


def _scan_archived() -> None:
    get_evaluation().scan_archived()


scan_archived = app.task(name="evaluation.scan_archived", ignore_result=True, acks_late=True)(
    _scan_archived
)


@cache
def wiki_service() -> WikiMigrations:
    return build_migrations(settings, build_kb(settings))


def _scan_wiki_batches() -> None:
    service = wiki_service()
    for batch_id in service.pending_batches():
        import_wiki_batch.delay(batch_id)


def _import_wiki_batch(batch_id: str) -> None:
    service = wiki_service()
    service.populate(batch_id)
    service.apply_approved(batch_id)


import_wiki_batch = app.task(name="kb.wiki.import", ignore_result=True, acks_late=True)(
    _import_wiki_batch
)
scan_wiki_batches = app.task(name="kb.wiki.scan", ignore_result=True)(_scan_wiki_batches)


def write_worker_notice(message: str, f: TextIO | None = None) -> None:
    # Celery's native signal notices bypass logging. Keep its lock-free fd write for shutdown.
    record = logging.LogRecord("celery.worker", logging.INFO, __file__, 0, message, (), None)
    stream = f if f is not None else sys.__stderr__
    if stream is None:
        return
    try:
        os.write(stream.fileno(), (JsonFormatter().format(record) + "\n").encode())
    except OSError:
        pass  # A closed console must not interrupt the shutdown signal.


def prepare_worker(instance: celery_worker.Worker, **_: object) -> None:
    instance.quiet = True
    celery_worker.safe_say = write_worker_notice
    configure_logging(settings.log_level)
    logging.captureWarnings(True)


def worker_logging(**_: object) -> None:
    configure_logging(settings.log_level)
    configure_pool_logging(app)
    if app.conf.worker_redirect_stdouts:
        app.log.redirect_stdouts(app.conf.worker_redirect_stdouts_level)


def pool_started(**_: object) -> None:
    worker_logging()
    log.info("%s initialized", current_process().name)


signals.celeryd_init.connect(prepare_worker)
signals.setup_logging.connect(worker_logging)
signals.worker_process_init.connect(pool_started)
