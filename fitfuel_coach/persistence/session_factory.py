"""Factory for ADK persistent SessionService backends.

Uses `DatabaseSessionService` (SQLite locally via aiosqlite, or Cloud SQL PostgreSQL in GCP)
so conversation history and session state persist across restarts. When deployed to Vertex AI
Agent Engine (`VERTEX_AGENT_ENGINE_ID`), selects `VertexAiSessionService`.
"""

from __future__ import annotations

from typing import Any

from fitfuel_coach.config.secrets import SecretManagerProvider, get_secret_provider
from fitfuel_coach.config.settings import FitFuelSettings, get_settings


def create_session_service(
    settings: FitFuelSettings | None = None,
    secret_provider: SecretManagerProvider | None = None,
) -> Any:
    """Create a persistent ADK SessionService based on runtime configuration."""
    cfg = settings or get_settings()
    secrets = secret_provider or (
        SecretManagerProvider(settings=cfg) if settings is not None else get_secret_provider()
    )

    if cfg.use_vertex_ai and cfg.gcp_project_id and cfg.vertex_agent_engine_id:
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=cfg.gcp_project_id,
            location=cfg.gcp_region,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    from google.adk.sessions import DatabaseSessionService

    db_url = secrets.resolve_session_db_url()
    return DatabaseSessionService(db_url=db_url)
