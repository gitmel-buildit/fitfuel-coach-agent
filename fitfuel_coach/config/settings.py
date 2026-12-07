"""Application settings including strategic model routing and persistence config."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class ModelRoutingSettings(BaseModel):
    """Explicit model routing tiers: Flash for low-latency tasks, Pro for complex planning."""

    fast_model: str = Field(
        default="gemini-flash-latest",
        description="Low-latency model for routing, quick logging, compaction, and self-eval critique.",
    )
    planning_model: str = Field(
        default="gemini-pro-latest",
        description="Higher-reasoning model for multi-constraint meal planning and progressive overload.",
    )


class CompactionSettings(BaseModel):
    """Configuration for ADK sliding-window and token-threshold history compaction."""

    compaction_interval: int = Field(default=4, ge=1, le=50)
    overlap_size: int = Field(default=1, ge=0, le=10)
    token_threshold: int = Field(default=8000, ge=500, le=200000)
    event_retention_size: int = Field(default=2, ge=1, le=20)


class FitFuelSettings(BaseModel):
    """Central runtime configuration loaded from environment variables."""

    app_name: str = Field(default="fitfuel_coach")
    environment: Literal["local", "staging", "production"] = Field(default="local")

    # Model routing & compaction
    models: ModelRoutingSettings = Field(default_factory=ModelRoutingSettings)
    compaction: CompactionSettings = Field(default_factory=CompactionSettings)

    # Persistence paths / URLs
    session_db_url: str = Field(
        default="sqlite+aiosqlite:///./.fitfuel_sessions.db",
        description="SQLAlchemy async DB URL for ADK DatabaseSessionService.",
    )
    store_db_path: Path = Field(
        default=Path("./.fitfuel_store.db"),
        description="SQLite database path for persistent athlete profiles, logs, and catalog.",
    )
    memory_db_path: Path = Field(
        default=Path("./.fitfuel_memory.db"),
        description="Local persistent SQLite fallback for long-term consolidated memories.",
    )

    # Observability & PII
    log_level: str = Field(default="INFO")
    otel_exporter: Literal["console", "otlp", "gcp_trace", "memory", "none"] = Field(
        default="console"
    )
    otel_otlp_endpoint: str = Field(default="http://localhost:4318/v1/traces")
    enable_cloud_dlp: bool = Field(default=False)

    # GCP / Secret Manager / Vertex AI
    gcp_project_id: str | None = Field(default=None)
    gcp_region: str = Field(default="us-central1")
    use_vertex_ai: bool = Field(default=False)
    use_secret_manager: bool = Field(default=False)
    gemini_secret_name: str = Field(default="fitfuel-gemini-api-key")
    session_db_secret_name: str = Field(default="fitfuel-session-db-url")
    vertex_agent_engine_id: str | None = Field(default=None)

    # Safety & HITL policy thresholds
    min_safe_daily_calories: int = Field(default=1200, ge=1200)
    max_auto_overload_increase_pct: float = Field(default=10.0, gt=0.0, le=25.0)
    max_grocery_auto_approve_usd: float = Field(default=0.0, ge=0.0)

    @classmethod
    def from_env(cls) -> FitFuelSettings:
        """Construct validated settings from environment variables."""

        def _bool(name: str, default: bool = False) -> bool:
            raw = os.getenv(name)
            if raw is None:
                return default
            return raw.strip().lower() in {"1", "true", "yes", "on"}

        return cls(
            app_name=os.getenv("FITFUEL_APP_NAME", "fitfuel_coach"),
            environment=os.getenv("FITFUEL_ENV", "local"),  # type: ignore[arg-type]
            models=ModelRoutingSettings(
                fast_model=os.getenv("FITFUEL_FAST_MODEL", "gemini-flash-latest"),
                planning_model=os.getenv("FITFUEL_PLANNING_MODEL", "gemini-pro-latest"),
            ),
            compaction=CompactionSettings(
                compaction_interval=int(os.getenv("FITFUEL_COMPACTION_INTERVAL", "4")),
                overlap_size=int(os.getenv("FITFUEL_COMPACTION_OVERLAP", "1")),
                token_threshold=int(os.getenv("FITFUEL_COMPACTION_TOKEN_THRESHOLD", "8000")),
                event_retention_size=int(os.getenv("FITFUEL_COMPACTION_RETENTION_SIZE", "2")),
            ),
            session_db_url=os.getenv(
                "FITFUEL_SESSION_DB_URL", "sqlite+aiosqlite:///./.fitfuel_sessions.db"
            ),
            store_db_path=Path(os.getenv("FITFUEL_STORE_DB_PATH", "./.fitfuel_store.db")),
            memory_db_path=Path(os.getenv("FITFUEL_MEMORY_DB_PATH", "./.fitfuel_memory.db")),
            log_level=os.getenv("FITFUEL_LOG_LEVEL", "INFO"),
            otel_exporter=os.getenv("FITFUEL_OTEL_EXPORTER", "console"),  # type: ignore[arg-type]
            otel_otlp_endpoint=os.getenv(
                "FITFUEL_OTEL_OTLP_ENDPOINT", "http://localhost:4318/v1/traces"
            ),
            enable_cloud_dlp=_bool("FITFUEL_ENABLE_CLOUD_DLP", False),
            gcp_project_id=os.getenv("GCP_PROJECT_ID") or None,
            gcp_region=os.getenv("GCP_REGION", "us-central1"),
            use_vertex_ai=_bool("GOOGLE_GENAI_USE_VERTEXAI", False),
            use_secret_manager=_bool("FITFUEL_USE_SECRET_MANAGER", False),
            gemini_secret_name=os.getenv("FITFUEL_GEMINI_SECRET_NAME", "fitfuel-gemini-api-key"),
            session_db_secret_name=os.getenv(
                "FITFUEL_SESSION_DB_SECRET_NAME", "fitfuel-session-db-url"
            ),
            vertex_agent_engine_id=os.getenv("VERTEX_AGENT_ENGINE_ID") or None,
        )


@lru_cache(maxsize=1)
def get_settings() -> FitFuelSettings:
    """Return cached runtime settings."""
    return FitFuelSettings.from_env()
