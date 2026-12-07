"""Secure secret resolution backed by Google Cloud Secret Manager with local env fallback.

Never hardcode API keys or database credentials in source files. In GCP environments
(FITFUEL_USE_SECRET_MANAGER=TRUE and GCP_PROJECT_ID set), secrets are fetched via
`google-cloud-secret-manager`. In local development, values are read from environment
variables (loaded from an untracked `.env` file).
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Protocol

from fitfuel_coach.config.settings import FitFuelSettings, get_settings

PLACEHOLDER_PREFIXES = ("replace-with-", "your-", "changeme", "dummy-key")


class SecretClientProtocol(Protocol):
    """Minimal protocol matching google.cloud.secretmanager.SecretManagerServiceClient."""

    def access_secret_version(self, *, request: dict[str, str]): ...


class SecretResolutionError(RuntimeError):
    """Raised when a required secret cannot be resolved securely."""


class SecretManagerProvider:
    """Resolves application secrets via GCP Secret Manager or local environment variables."""

    def __init__(
        self,
        settings: FitFuelSettings | None = None,
        client: SecretClientProtocol | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._cache: dict[str, str] = {}

    def _get_gcp_client(self) -> SecretClientProtocol:
        if self._client is not None:
            return self._client
        try:
            from google.cloud import secretmanager  # type: ignore[import-untyped]
        except ImportError as exc:
            raise SecretResolutionError(
                "google-cloud-secret-manager is not installed. Install with `pip install '.[gcp]'` "
                "or set FITFUEL_USE_SECRET_MANAGER=FALSE for local development."
            ) from exc
        self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        *,
        secret_name: str,
        env_var: str,
        version: str = "latest",
        required: bool = False,
    ) -> str | None:
        """Fetch a secret from GCP Secret Manager (when enabled) or environment variables."""
        cache_key = f"{secret_name}:{version}:{env_var}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        value: str | None = None

        if self._settings.use_secret_manager:
            if not self._settings.gcp_project_id:
                raise SecretResolutionError(
                    "FITFUEL_USE_SECRET_MANAGER=TRUE requires GCP_PROJECT_ID to be set."
                )
            resource_name = (
                f"projects/{self._settings.gcp_project_id}/secrets/{secret_name}"
                f"/versions/{version}"
            )
            client = self._get_gcp_client()
            response = client.access_secret_version(request={"name": resource_name})
            value = response.payload.data.decode("utf-8").strip()
        else:
            raw = os.getenv(env_var)
            value = raw.strip() if raw else None

        if value and value.lower().startswith(PLACEHOLDER_PREFIXES):
            value = None

        if required and not value:
            source = (
                f"GCP Secret Manager ({secret_name})"
                if self._settings.use_secret_manager
                else f"environment variable {env_var}"
            )
            raise SecretResolutionError(f"Required secret missing from {source}.")

        if value is not None:
            self._cache[cache_key] = value
        return value

    def resolve_gemini_api_key(self, *, required: bool = False) -> str | None:
        """Resolve the Gemini API key (unused when Vertex AI ADC auth is active)."""
        if self._settings.use_vertex_ai:
            return None
        return self.get_secret(
            secret_name=self._settings.gemini_secret_name,
            env_var="GEMINI_API_KEY",
            required=required,
        )

    def resolve_session_db_url(self) -> str:
        """Resolve the persistent session DB connection URL."""
        secret_url = self.get_secret(
            secret_name=self._settings.session_db_secret_name,
            env_var="FITFUEL_SESSION_DB_URL",
            required=False,
        )
        return secret_url or self._settings.session_db_url

    def bootstrap_runtime_env(self) -> None:
        """Populate GEMINI_API_KEY in-process when resolved from Secret Manager."""
        if self._settings.use_secret_manager and not self._settings.use_vertex_ai:
            api_key = self.resolve_gemini_api_key(required=True)
            if api_key:
                os.environ["GEMINI_API_KEY"] = api_key


@lru_cache(maxsize=1)
def get_secret_provider() -> SecretManagerProvider:
    """Return a cached SecretManagerProvider instance."""
    return SecretManagerProvider()
