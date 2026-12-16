import json
import logging
import logging.config
import os
from typing import Any


_STRUCTURED_EXTRA_KEYS = (
    "contract_id",
    "run_id",
    "engine",
    "model",
    "status_code",
    "duration_ms",
)

LOG_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {
            "()": "app.middleware.RequestIdFilter",
        },
    },
    "formatters": {
        "default": {
            "format": (
                "%(asctime)s %(levelname)s [request_id=%(request_id)s] "
                "%(name)s: %(message)s"
            ),
        },
        "json": {
            "()": "app.logging_config.JsonFormatter",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "default",
            "filters": ["request_id"],
            "stream": "ext://sys.stdout",
        },
    },
    "root": {
        "level": "INFO",
        "handlers": ["console"],
    },
}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, ready for log shippers (ELK, Loki, CloudWatch)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "message": record.getMessage(),
        }
        for key in _STRUCTURED_EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(log_format: str | None = None) -> None:
    """Configure logging so application INFO messages are visible.

    ``LOG_FORMAT=json`` (or ``log_format="json"``) switches to structured logs.
    The environment is read directly so importing the app never requires the
    full settings object.
    """

    chosen = (log_format or os.getenv("LOG_FORMAT") or "text").strip().lower()
    config = json.loads(json.dumps(LOG_CONFIG))  # deep copy; LOG_CONFIG stays pristine
    if chosen == "json":
        config["handlers"]["console"]["formatter"] = "json"
    logging.config.dictConfig(config)
