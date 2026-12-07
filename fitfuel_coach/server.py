"""FastAPI + ADK Runner service entrypoint for local execution and Cloud Run deployment."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from fitfuel_coach.agent import app as adk_app
from fitfuel_coach.config.settings import get_settings
from fitfuel_coach.observability.logging_setup import configure_structured_logging, get_logger, log_event
from fitfuel_coach.observability.tracing import configure_tracing, get_tracer
from fitfuel_coach.persistence.memory_manager import get_memory_consolidator
from fitfuel_coach.persistence.session_factory import create_session_service

logger = get_logger("server")
tracer = get_tracer("fitfuel_coach.server")


class ChatRequest(BaseModel):
    """Validated HTTP request payload for chatting with FitFuel Coach."""

    user_id: str = Field(default="athlete_alex", min_length=3, max_length=64)
    session_id: str = Field(default="session_default", min_length=3, max_length=64)
    message: str = Field(..., min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    """Structured HTTP chat response including pending HITL confirmation details if paused."""

    session_id: str
    reply: str
    pending_confirmations: list[dict[str, Any]] = Field(default_factory=list)


_RUNNER: Any = None
_SESSION_SERVICE: Any = None


@asynccontextmanager
async def lifespan(_fastapi_app: FastAPI):
    global _RUNNER, _SESSION_SERVICE
    settings = get_settings()
    configure_structured_logging(settings)
    configure_tracing(settings)

    from google.adk.runners import Runner

    _SESSION_SERVICE = create_session_service(settings)
    _RUNNER = Runner(app=adk_app, session_service=_SESSION_SERVICE)
    log_event(
        logger,
        "server_started",
        "FitFuel Coach FastAPI + ADK Runner initialized",
        app_name=settings.app_name,
        fast_model=settings.models.fast_model,
        planning_model=settings.models.planning_model,
    )
    yield
    await get_memory_consolidator().flush()
    log_event(logger, "server_stopped", "Flushed async memory tasks and shut down cleanly")


api = FastAPI(title="FitFuel Coach Agent API", version="0.1.0", lifespan=lifespan)


@api.get("/health")
async def health_check() -> dict[str, str]:
    """Liveness and readiness check for Cloud Run / Kubernetes."""
    settings = get_settings()
    return {
        "status": "ok",
        "service": "fitfuel-coach-agent",
        "fast_model": settings.models.fast_model,
        "planning_model": settings.models.planning_model,
    }


@api.post("/chat", response_model=ChatResponse)
async def chat_endpoint(req: ChatRequest) -> ChatResponse:
    """Execute one conversational turn with persistent session state and OTel tracing."""
    from google.genai import types as genai_types

    settings = get_settings()
    with tracer.start_as_current_span("http.chat") as span:
        span.set_attribute("fitfuel.user_id", req.user_id)
        span.set_attribute("fitfuel.session_id", req.session_id)

        session = await _SESSION_SERVICE.get_session(
            app_name=settings.app_name,
            user_id=req.user_id,
            session_id=req.session_id,
        )
        if session is None:
            await _SESSION_SERVICE.create_session(
                app_name=settings.app_name,
                user_id=req.user_id,
                session_id=req.session_id,
                state={"athlete_id": req.user_id},
            )

        user_msg = genai_types.Content(role="user", parts=[genai_types.Part(text=req.message)])
        reply_chunks: list[str] = []
        pending_confirmations: list[dict[str, Any]] = []

        async for event in _RUNNER.run_async(
            user_id=req.user_id,
            session_id=req.session_id,
            new_message=user_msg,
        ):
            content = getattr(event, "content", None)
            parts = getattr(content, "parts", None) or []
            for part in parts:
                fc = getattr(part, "function_call", None)
                if fc is not None and getattr(fc, "name", "") == "adk_request_confirmation":
                    pending_confirmations.append({"id": getattr(fc, "id", ""), "args": dict(fc.args or {})})
                if getattr(event, "is_final_response", lambda: False)() and getattr(part, "text", None):
                    reply_chunks.append(part.text)

        return ChatResponse(
            session_id=req.session_id,
            reply="\n".join(reply_chunks).strip() or "Awaiting human confirmation to continue.",
            pending_confirmations=pending_confirmations,
        )
