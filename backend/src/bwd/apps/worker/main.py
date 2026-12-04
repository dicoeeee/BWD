from celery import Celery
from celery.signals import setup_logging

from bwd.kernel.logging import configure_logging
from bwd.kernel.settings import Settings

settings = Settings()
app = Celery("bwd", broker=settings.redis_dsn)


def worker_logging(**_: object) -> None:
    configure_logging(settings.log_level)


setup_logging.connect(worker_logging)
