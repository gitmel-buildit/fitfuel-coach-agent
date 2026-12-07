"""OpenTelemetry distributed tracing setup for FitFuel Coach.

Links spans across user request -> CoachCoordinator -> Specialist Sub-Agents -> Tool calls ->
Async Memory Consolidation, exporting to Cloud Trace in GCP or OTLP/Console/InMemory locally.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fitfuel_coach.config.settings import FitFuelSettings, get_settings

try:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback when opentelemetry-sdk is absent
    OTEL_AVAILABLE = False
    trace = None  # type: ignore[assignment]
    InMemorySpanExporter = None  # type: ignore[assignment]


class _NoOpSpan:
    """Minimal span stub when OpenTelemetry is unavailable."""

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def set_attributes(self, attributes: dict[str, Any]) -> None:
        return None

    def record_exception(self, exc: BaseException) -> None:
        return None

    def end(self) -> None:
        return None

    def __enter__(self) -> _NoOpSpan:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        return None


class _NoOpTracer:
    @contextmanager
    def start_as_current_span(self, name: str, **kwargs: Any) -> Iterator[_NoOpSpan]:
        yield _NoOpSpan()

    def start_span(self, name: str, **kwargs: Any) -> _NoOpSpan:
        return _NoOpSpan()


_TRACER_PROVIDER: Any = None
_MEMORY_EXPORTER: Any = None


def configure_tracing(
    settings: FitFuelSettings | None = None,
    *,
    force_reconfigure: bool = False,
) -> Any:
    """Initialize OpenTelemetry TracerProvider with the configured exporter."""
    global _TRACER_PROVIDER, _MEMORY_EXPORTER

    if not OTEL_AVAILABLE:
        return None

    if _TRACER_PROVIDER is not None and not force_reconfigure:
        return _TRACER_PROVIDER

    cfg = settings or get_settings()
    resource = Resource.create(
        {
            "service.name": "fitfuel-coach-agent",
            "service.version": "0.1.0",
            "deployment.environment": cfg.environment,
        }
    )
    provider = TracerProvider(resource=resource)

    exporter_mode = cfg.otel_exporter
    if exporter_mode == "gcp_trace":
        try:
            from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
                CloudTraceSpanExporter,
            )

            exporter = CloudTraceSpanExporter(project_id=cfg.gcp_project_id)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        except ImportError:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif exporter_mode == "otlp":
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            exporter = OTLPSpanExporter(endpoint=cfg.otel_otlp_endpoint)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        except ImportError:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif exporter_mode == "memory":
        _MEMORY_EXPORTER = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_MEMORY_EXPORTER))
    elif exporter_mode == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif exporter_mode == "none":
        pass

    trace.set_tracer_provider(provider)
    _TRACER_PROVIDER = provider
    return provider


def get_memory_exporter() -> Any:
    """Return the active InMemorySpanExporter (available when otel_exporter='memory')."""
    return _MEMORY_EXPORTER


def get_tracer(name: str = "fitfuel_coach") -> Any:
    """Return an OpenTelemetry Tracer (or safe no-op tracer if OTel is not installed)."""
    if not OTEL_AVAILABLE:
        return _NoOpTracer()
    if _TRACER_PROVIDER is None:
        return trace.get_tracer(name)
    return _TRACER_PROVIDER.get_tracer(name)


def get_current_trace_context() -> dict[str, str | None]:
    """Extract current OpenTelemetry trace_id and span_id for log-trace correlation."""
    if not OTEL_AVAILABLE:
        return {"trace_id": None, "span_id": None}
    span = trace.get_current_span()
    if span is None:
        return {"trace_id": None, "span_id": None}
    ctx = span.get_span_context()
    if not ctx or not ctx.is_valid:
        return {"trace_id": None, "span_id": None}
    return {
        "trace_id": format(ctx.trace_id, "032x"),
        "span_id": format(ctx.span_id, "016x"),
    }
