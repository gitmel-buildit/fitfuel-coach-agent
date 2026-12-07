"""ADK ObservabilityPlugin: OpenTelemetry spans + Intent vs. Outcome structured JSON logging.

Hooks into every agent and tool invocation across the multi-agent tree to record:
1. Distributed OpenTelemetry spans (`agent.<name>`, `tool.<name>`).
2. Explicit **intent** before tool execution (`event="tool_intent"`).
3. Explicit **actual outcome** after tool execution (`event="tool_outcome"`), including
   latency, status, error recovery code, and whether outcome aligned with intent.
4. PII-redacted payloads on every emitted event.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from fitfuel_coach.observability.logging_setup import get_logger, log_event
from fitfuel_coach.observability.pii_redactor import PiiRedactor, get_pii_redactor
from fitfuel_coach.observability.tracing import get_tracer
from fitfuel_coach.schemas.models import ToolErrorResponse

try:
    from google.adk.plugins.base_plugin import BasePlugin
except ImportError:  # pragma: no cover - allows standalone unit tests without google-adk

    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name


class ObservabilityPlugin(BasePlugin):
    """Captures distributed traces and intent-vs-outcome structured logs for all ADK calls."""

    def __init__(
        self,
        name: str = "fitfuel_observability",
        redactor: PiiRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._logger = get_logger("plugins.observability")
        self._redactor = redactor or get_pii_redactor()
        self._tracer = get_tracer("fitfuel_coach.plugins.observability")
        self._active_tool_state: dict[str, dict[str, Any]] = {}
        self._active_agent_spans: dict[str, Any] = {}

    @staticmethod
    def _tool_key(tool_name: str, tool_context: Any) -> str:
        inv_id = getattr(tool_context, "invocation_id", "local")
        fc_id = getattr(tool_context, "function_call_id", None) or tool_name
        return f"{inv_id}:{tool_name}:{fc_id}"

    async def before_agent_callback(
        self,
        *,
        agent: Any,
        callback_context: Any,
    ) -> None:
        agent_name = getattr(agent, "name", "unknown_agent")
        inv_id = getattr(callback_context, "invocation_id", "local")
        span_key = f"{inv_id}:{agent_name}"
        span = self._tracer.start_span(f"agent.{agent_name}")
        span.set_attribute("adk.agent.name", agent_name)
        span.set_attribute("adk.invocation_id", str(inv_id))
        self._active_agent_spans[span_key] = (span, time.perf_counter())

        log_event(
            self._logger,
            "agent_invocation_started",
            f"Starting agent '{agent_name}'",
            agent_name=agent_name,
            invocation_id=str(inv_id),
        )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: Any,
        callback_context: Any,
    ) -> None:
        agent_name = getattr(agent, "name", "unknown_agent")
        inv_id = getattr(callback_context, "invocation_id", "local")
        span_key = f"{inv_id}:{agent_name}"
        entry = self._active_agent_spans.pop(span_key, None)
        duration_ms = 0.0
        if entry is not None:
            span, started = entry
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            span.set_attribute("adk.agent.duration_ms", duration_ms)
            span.end()

        log_event(
            self._logger,
            "agent_invocation_completed",
            f"Completed agent '{agent_name}' in {duration_ms}ms",
            agent_name=agent_name,
            invocation_id=str(inv_id),
            latency_ms=duration_ms,
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        """Record the agent's INTENDED tool action before execution begins."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        inv_id = str(getattr(tool_context, "invocation_id", "local"))
        redacted_args = self._redactor.redact_payload(dict(tool_args or {}))

        span = self._tracer.start_span(f"tool.{tool_name}")
        span.set_attribute("adk.tool.name", tool_name)
        span.set_attribute("adk.agent.name", agent_name)
        span.set_attribute("adk.invocation_id", inv_id)

        key = self._tool_key(tool_name, tool_context)
        self._active_tool_state[key] = {
            "span": span,
            "started": time.perf_counter(),
            "intended_tool": tool_name,
            "intended_args": redacted_args,
            "agent_name": agent_name,
        }

        log_event(
            self._logger,
            "tool_intent",
            f"Agent '{agent_name}' intends to invoke tool '{tool_name}'",
            agent_name=agent_name,
            invocation_id=inv_id,
            intended_action=tool_name,
            intended_args=redacted_args,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        result: Any,
    ) -> dict[str, Any] | None:
        """Record the ACTUAL outcome after execution and compare against recorded intent."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        inv_id = str(getattr(tool_context, "invocation_id", "local"))
        key = self._tool_key(tool_name, tool_context)
        state = self._active_tool_state.pop(key, None)

        duration_ms = 0.0
        intended_args = self._redactor.redact_payload(dict(tool_args or {}))
        if state is not None:
            duration_ms = round((time.perf_counter() - state["started"]) * 1000.0, 2)
            intended_args = state["intended_args"]

        actual_status = "ok"
        error_code = None
        if isinstance(result, dict):
            actual_status = str(result.get("status", "ok"))
            error_code = result.get("error_code")

        intent_outcome_aligned = actual_status in {"ok", "confirmed", "pending_confirmation"}

        if state is not None:
            span = state["span"]
            span.set_attribute("adk.tool.status", actual_status)
            span.set_attribute("adk.tool.latency_ms", duration_ms)
            span.set_attribute("adk.tool.intent_outcome_aligned", intent_outcome_aligned)
            if error_code:
                span.set_attribute("adk.tool.error_code", str(error_code))
            span.end()

        log_event(
            self._logger,
            "tool_outcome",
            f"Tool '{tool_name}' completed with status='{actual_status}' in {duration_ms}ms",
            level=logging.WARNING if actual_status == "error" else logging.INFO,
            agent_name=agent_name,
            invocation_id=inv_id,
            intended_action=tool_name,
            intended_args=intended_args,
            actual_status=actual_status,
            error_code=error_code,
            intent_outcome_aligned=intent_outcome_aligned,
            latency_ms=duration_ms,
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Convert unexpected tool exceptions into traced, guided recovery payloads."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        inv_id = str(getattr(tool_context, "invocation_id", "local"))
        key = self._tool_key(tool_name, tool_context)
        state = self._active_tool_state.pop(key, None)

        duration_ms = 0.0
        if state is not None:
            duration_ms = round((time.perf_counter() - state["started"]) * 1000.0, 2)
            span = state["span"]
            span.record_exception(error)
            span.set_attribute("adk.tool.status", "exception")
            span.end()

        log_event(
            self._logger,
            "tool_outcome",
            f"Tool '{tool_name}' raised {type(error).__name__}",
            level=logging.ERROR,
            agent_name=agent_name,
            invocation_id=inv_id,
            intended_action=tool_name,
            actual_status="exception",
            intent_outcome_aligned=False,
            exception_type=type(error).__name__,
            latency_ms=duration_ms,
        )

        return ToolErrorResponse(
            error_code="UNEXPECTED_TOOL_EXCEPTION",
            reason=f"Tool '{tool_name}' encountered an internal error ({type(error).__name__}).",
            suggested_recovery_action=(
                "Inspect the arguments you passed, ensure all IDs and numeric bounds are valid, "
                "and retry once or explain the limitation transparently to the athlete."
            ),
            valid_alternatives=[],
        ).model_dump(mode="json")
