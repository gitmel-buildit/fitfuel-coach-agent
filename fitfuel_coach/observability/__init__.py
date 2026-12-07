"""Observability stack: PII redaction, structured JSON logging, and OpenTelemetry tracing."""

from fitfuel_coach.observability.logging_setup import configure_structured_logging, get_logger, log_event
from fitfuel_coach.observability.pii_redactor import PiiRedactor, get_pii_redactor
from fitfuel_coach.observability.tracing import configure_tracing, get_current_trace_context, get_tracer

__all__ = [
    "PiiRedactor",
    "configure_structured_logging",
    "configure_tracing",
    "get_current_trace_context",
    "get_logger",
    "get_pii_redactor",
    "get_tracer",
    "log_event",
]
