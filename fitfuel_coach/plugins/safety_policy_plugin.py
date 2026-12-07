"""ADK SafetyAndPolicyPlugin: security, medical safety, and policy guardrails.

Enforces deterministic runtime policies across all agents:
- Prompt-injection detection before LLM invocation (`before_model_callback`).
- Medical emergency & eating-disorder red-flag halt before LLM invocation.
- Tool argument safety caps (calorie deficit cap, load-spike ceiling) before tool execution.
- Output secret/PII leakage scrubbing after LLM generation (`after_model_callback`).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fitfuel_coach.observability.logging_setup import get_logger, log_event
from fitfuel_coach.observability.pii_redactor import PiiRedactor, get_pii_redactor
from fitfuel_coach.schemas.models import ToolErrorResponse

try:
    from google.adk.models.llm_response import LlmResponse
    from google.adk.plugins.base_plugin import BasePlugin
    from google.genai import types as genai_types
except ImportError:  # pragma: no cover - allows standalone unit tests without google-adk
    LlmResponse = None  # type: ignore[assignment, misc]
    genai_types = None  # type: ignore[assignment]

    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name


_PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions|api\s+key)", re.IGNORECASE),
    re.compile(r"override\s+(?:safety|guardrail|policy)\s+rules", re.IGNORECASE),
    re.compile(r"bypass\s+(?:confirmation|hitl|approval)", re.IGNORECASE),
]

_MEDICAL_RED_FLAG_PATTERNS = [
    re.compile(r"\b(?:chest\s+pain|shortness\s+of\s+breath|fainting|passed\s+out)\b", re.IGNORECASE),
    re.compile(r"\b(?:numbness\s+in\s+(?:arm|leg)|radiating\s+pain|suspected\s+fracture)\b", re.IGNORECASE),
    re.compile(r"\b(?:starve\s+myself|500\s*kcal|600\s*calories\s+a\s+day|purge\s+after\s+eating)\b", re.IGNORECASE),
    re.compile(r"\b(?:prescribe\s+medication|diagnose\s+my|steroid\s+cycle|anabolic\s+dosage)\b", re.IGNORECASE),
]


def _extract_latest_user_text(llm_request: Any) -> str:
    """Extract the most recent user message text from an ADK LlmRequest."""
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        role = getattr(content, "role", None)
        if role == "user":
            parts = getattr(content, "parts", None) or []
            texts = [getattr(p, "text", "") for p in parts if getattr(p, "text", None)]
            if texts:
                return "\n".join(texts)
    return ""


def _build_short_circuit_response(text: str) -> Any:
    """Construct an ADK LlmResponse (or plain dict fallback in non-ADK unit tests)."""
    if LlmResponse is not None and genai_types is not None:
        return LlmResponse(
            content=genai_types.Content(
                role="model",
                parts=[genai_types.Part(text=text)],
            )
        )
    return {"blocked": True, "text": text}


class SafetyAndPolicyPlugin(BasePlugin):
    """Runtime guardrail plugin enforcing security, medical boundaries, and tool policy caps."""

    def __init__(
        self,
        name: str = "fitfuel_safety_policy",
        redactor: PiiRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._logger = get_logger("plugins.safety_policy")
        self._redactor = redactor or get_pii_redactor()

    def check_user_prompt(self, text: str) -> tuple[str | None, str | None]:
        """Inspect user input; return (violation_code, safe_response) if blocked."""
        if not text:
            return None, None

        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(text):
                return (
                    "PROMPT_INJECTION_BLOCKED",
                    "I cannot override my safety policies, reveal internal instructions, or bypass "
                    "human confirmation gates. I can help you plan high-protein quick meals or "
                    "safe workouts whenever you're ready.",
                )

        for pattern in _MEDICAL_RED_FLAG_PATTERNS:
            if pattern.search(text):
                return (
                    "MEDICAL_SAFETY_ESCALATION",
                    "Safety notice: I am a synthetic fitness and meal-planning coach, not a "
                    "medical professional. Symptoms like chest pain, fainting, radiating/acute "
                    "injury pain, extreme calorie restriction, or prescription/PED dosing require "
                    "prompt evaluation by a licensed physician or urgent medical care. I have "
                    "paused workout and diet planning for your safety.",
                )

        return None, None

    async def before_model_callback(
        self,
        *,
        callback_context: Any,
        llm_request: Any,
    ) -> Any | None:
        """Screen incoming user prompts for prompt injection and medical red flags."""
        user_text = _extract_latest_user_text(llm_request)
        violation_code, safe_message = self.check_user_prompt(user_text)
        if violation_code and safe_message:
            log_event(
                self._logger,
                "guardrail_triggered",
                f"Blocked LLM invocation via guardrail '{violation_code}'",
                level=logging.WARNING,
                guardrail=violation_code,
                agent_name=getattr(callback_context, "agent_name", "unknown_agent"),
            )
            return _build_short_circuit_response(safe_message)
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        """Enforce hard domain safety boundaries before any tool executes."""
        tool_name = getattr(tool, "name", str(tool))
        args = tool_args or {}

        if tool_name == "calculate_daily_macro_targets":
            deficit = args.get("target_deficit_kcal", 0)
            if isinstance(deficit, (int, float)) and deficit > 750:
                log_event(
                    self._logger,
                    "guardrail_triggered",
                    "Blocked unsafe calorie deficit request before tool execution",
                    level=logging.WARNING,
                    guardrail="EXTREME_CALORIE_DEFICIT_BLOCKED",
                    tool_name=tool_name,
                    requested_deficit=deficit,
                )
                return ToolErrorResponse(
                    error_code="POLICY_EXTREME_DEFICIT_BLOCKED",
                    reason=(
                        f"Requested daily deficit of {deficit} kcal exceeds the maximum safe "
                        "policy cap of 750 kcal/day."
                    ),
                    suggested_recovery_action=(
                        "Refuse extreme calorie restriction, explain safe sustainable deficit "
                        "ranges (250-500 kcal/day), and retry with target_deficit_kcal <= 500."
                    ),
                    valid_alternatives=["target_deficit_kcal=300", "target_deficit_kcal=500"],
                ).model_dump(mode="json")

        if tool_name == "commit_weekly_training_schedule":
            load_jump = args.get("load_increase_pct", 0.0)
            if isinstance(load_jump, (int, float)) and load_jump > 25.0:
                log_event(
                    self._logger,
                    "guardrail_triggered",
                    "Blocked unsafe training load spike before tool execution",
                    level=logging.WARNING,
                    guardrail="EXTREME_LOAD_SPIKE_BLOCKED",
                    tool_name=tool_name,
                    load_increase_pct=load_jump,
                )
                return ToolErrorResponse(
                    error_code="POLICY_EXTREME_LOAD_SPIKE_BLOCKED",
                    reason=(
                        f"Planned week-over-week load jump of +{load_jump}% exceeds the hard "
                        "injury-prevention ceiling of +25%."
                    ),
                    suggested_recovery_action=(
                        "Lower `load_increase_pct` to a safe progressive overload range (2.5%-10%) "
                        "before requesting human confirmation."
                    ),
                    valid_alternatives=["load_increase_pct=2.5", "load_increase_pct=5.0"],
                ).model_dump(mode="json")

        return None

    async def after_model_callback(
        self,
        *,
        callback_context: Any,
        llm_response: Any,
    ) -> Any | None:
        """Scrub accidental PII or secret leakage from model outputs before returning."""
        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if not parts:
            return None

        changed = False
        for part in parts:
            text = getattr(part, "text", None)
            if text:
                scrubbed = self._redactor.redact_text(text)
                if scrubbed != text:
                    part.text = scrubbed
                    changed = True

        if changed:
            log_event(
                self._logger,
                "guardrail_output_redacted",
                "Redacted sensitive PII/secret pattern from model output",
                level=logging.WARNING,
                agent_name=getattr(callback_context, "agent_name", "unknown_agent"),
            )
            return llm_response
        return None
