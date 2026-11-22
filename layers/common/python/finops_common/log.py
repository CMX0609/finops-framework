"""Structured logger: one JSON object per line on stdout.

Lambda sends stdout to the function's CloudWatch log group, so every line is
queryable in Logs Insights by field (for example `filter event = "state_write"`).

Usage:
    log = get_logger("scanner-ec2")
    log.info("region_scanned", region="us-east-1", resources=3)
"""
import datetime as _dt
import json
import logging
import os
import sys


class _JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "level": record.levelname,
            "component": record.name.removeprefix("finops."),
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}) or {})
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class _StdoutHandler(logging.StreamHandler):
    """Always writes to the current sys.stdout (Lambda's, or pytest's capture)."""

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value):
        pass


class StructuredLogger:
    """Thin wrapper so callers write log.info("event", key=value)."""

    def __init__(self, logger, context=None):
        self._logger = logger
        self._context = dict(context or {})

    def bind(self, **context):
        """Return a logger that adds these fields to every line (e.g. run_id)."""
        return StructuredLogger(self._logger, {**self._context, **context})

    def _log(self, level, event, exc_info=False, **fields):
        self._logger.log(level, event, exc_info=exc_info,
                         extra={"fields": {**self._context, **fields}})

    def debug(self, event, **fields):
        self._log(logging.DEBUG, event, **fields)

    def info(self, event, **fields):
        self._log(logging.INFO, event, **fields)

    def warning(self, event, **fields):
        self._log(logging.WARNING, event, **fields)

    def error(self, event, exc_info=False, **fields):
        self._log(logging.ERROR, event, exc_info=exc_info, **fields)


def get_logger(component, level=None):
    """Logger named finops.<component>. Level from LOG_LEVEL, default INFO."""
    logger = logging.getLogger(f"finops.{component}")
    if not getattr(logger, "_finops_configured", False):
        handler = _StdoutHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
        # Don't also pass lines to the Lambda runtime's root handler (duplicates).
        logger.propagate = False
        logger._finops_configured = True
    logger.setLevel(level or os.environ.get("LOG_LEVEL", "INFO").upper())
    return StructuredLogger(logger)
