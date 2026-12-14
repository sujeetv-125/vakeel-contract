import logging.config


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


def configure_logging() -> None:
    """Configure standard logging so application INFO messages are visible."""

    logging.config.dictConfig(LOG_CONFIG)
