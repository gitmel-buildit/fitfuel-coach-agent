"""Structured JSON logging with mandatory PII redaction and OpenTelemetry trace correlation.

Emits Google Cloud Logging-compatible JSON records (`severity`, `timestamp`, `event`,
`trace_id`, `span_id`, `metadata`) rather than unstructured print statements.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from fitfuel_coach.config.settings import FitFuelSettings, get_settings
from fitfuel_coach.observability.pii_redactor import PiiRedactor, get_pii_redactor
from fitfuel_coach.observability.tracing import get_current_trace_context


class CloudJsonFormatter(logging.Formatter):
    """Formats every log record as PII-redacted structured JSON with trace correlation."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor or get_pii_redactor()

    def format(self, record: logging.LogRecord) -> str:
        trace_ctx = get_current_trace_context()
        raw_message = record.getMessage()
        extra_event = getattr(record, "fitfuel_event", None)
        extra_metadata = getattr(record, "fitfuel_metadata", None)

        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": record.levelname,
            "service": "fitfuel-coach-agent",
            "logger": record.name,
            "event": extra_event or "log",
            "message": self._redactor.redact_text(raw_message),
            "trace_id": trace_ctx["trace_id"],
            "span_id": trace_ctx["span_id"],
        }

        if extra_metadata is not None:
            payload["metadata"] = self._redactor.redact_payload(extra_metadata)

        if record.exc_info:
            payload["exception"] = self._redactor.redact_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str, ensure_ascii=True)


def configure_structured_logging(
    settings: FitFuelSettings | None = None,
    *,
    stream: Any | None = None,
    redactor: PiiRedactor | None = None,
) -> logging.Logger:
    """Attach a structured JSON handler to the `fitfuel_coach` logger hierarchy."""
    cfg = settings or get_settings()
    root_logger = logging.getLogger("fitfuel_coach")
    root_logger.setLevel(getattr(logging, cfg.log_level.upper(), logging.INFO))
    root_logger.propagate = False

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(CloudJsonFormatter(redactor=redactor))
    root_logger.handlers = [handler]
    return root_logger


def get_logger(name: str = "fitfuel_coach") -> logging.Logger:
    """Return a child logger under `fitfuel_coach` with JSON formatting enabled."""
    base = logging.getLogger("fitfuel_coach")
    if not base.handlers:
        configure_structured_logging()
    if name == "fitfuel_coach" or name.startswith("fitfuel_coach."):
        return logging.getLogger(name)
    return logging.getLogger(f"fitfuel_coach.{name}")


def log_event(
    logger: logging.Logger,
    event: str,
    message: str,
    *,
    level: int = logging.INFO,
    **metadata: Any,
) -> None:
    """Emit a structured JSON log event with automatic PII redaction."""
    logger.log(
        level,
        message,
        extra={
            "fitfuel_event": event,
            "fitfuel_metadata": metadata,
        },
    )
