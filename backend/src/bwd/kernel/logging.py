import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

request_id: ContextVar[str] = ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id.get(),
            "pid": record.process,
        }
        for key in ("healing_task_id", "batch_run_id", "snapshot_id", "release_id"):
            if value := getattr(record, key, None):
                data[key] = value
        for key in ("lock_name", "wait_ms", "hold_ms", "threshold_ms"):
            if (value := getattr(record, key, None)) is not None:
                data[key] = value
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


def json_handler() -> logging.Handler:
    # Celery redirects sys.stderr for task prints. Use the underlying stream for log records.
    handler = logging.StreamHandler(sys.__stderr__)
    handler.setFormatter(JsonFormatter())
    return handler


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level, handlers=[json_handler()], force=True)
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # The request middleware emits the access log with its request ID still in scope.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
