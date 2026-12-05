import logging
import os
import sys
from typing import TextIO

from celery import Celery, signals
from celery.apps import worker as celery_worker
from celery.platforms import current_process
from celery.utils.log import get_multiprocessing_logger

from bwd.kernel.logging import JsonFormatter, configure_logging, json_handler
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
