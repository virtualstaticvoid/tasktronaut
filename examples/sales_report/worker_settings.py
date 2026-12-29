"""Settings for `rq worker`, which only configures logging for itself by default."""

DICT_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"example": {"format": "[%(name)s] %(message)s"}},
    "handlers": {
        "example": {"class": "logging.StreamHandler", "formatter": "example"},
    },
    "loggers": {
        "sales_process": {"level": "INFO", "handlers": ["example"]},
        "tasktronaut": {"level": "INFO", "handlers": ["example"]},
    },
}
