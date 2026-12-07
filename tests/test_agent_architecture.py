"""Tests for multi-agent ADK topology, model routing, secret hygiene, and compaction config."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from fitfuel_coach.config.secrets import SecretManagerProvider, SecretResolutionError
from fitfuel_coach.config.settings import FitFuelSettings

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_secret_manager_provider_fetches_from_gcp_client_and_env_fallback(monkeypatch):
    # Local env mode
    monkeypatch.setenv("GEMINI_API_KEY", "test-local-token-value")
    local_cfg = FitFuelSettings(use_secret_manager=False, use_vertex_ai=False)
    local_provider = SecretManagerProvider(settings=local_cfg)
    assert local_provider.resolve_gemini_api_key(required=True) == "test-local-token-value"

    # Rejects placeholder values
    monkeypatch.setenv("GEMINI_API_KEY", "replace-with-your-local-gemini-api-key")
    placeholder_provider = SecretManagerProvider(settings=local_cfg)
    with pytest.raises(SecretResolutionError):
        placeholder_provider.resolve_gemini_api_key(required=True)

    # GCP Secret Manager mode (mocked client)
    class FakeSecretClient:
        def __init__(self) -> None:
            self.requested_names: list[str] = []

        def access_secret_version(self, *, request: dict[str, str]):
            self.requested_names.append(request["name"])
            return SimpleNamespace(payload=SimpleNamespace(data=b"sm-resolved-secret"))

    fake_client = FakeSecretClient()
    gcp_cfg = FitFuelSettings(
        use_secret_manager=True,
        gcp_project_id="synthetic-gcp-proj",
        use_vertex_ai=False,
    )
    gcp_provider = SecretManagerProvider(settings=gcp_cfg, client=fake_client)
    assert gcp_provider.resolve_gemini_api_key(required=True) == "sm-resolved-secret"
    assert (
        fake_client.requested_names[0]
        == "projects/synthetic-gcp-proj/secrets/fitfuel-gemini-api-key/versions/latest"
    )


def test_no_hardcoded_secrets_or_internal_urls_in_repository():
    secret_pattern = re.compile(r"(AIza[0-9A-Za-z\-_]{25,}|sk-[0-9A-Za-z]{20,})")
    internal_pattern = re.compile(
        r"\.corp\.google\.com|google3/|/google/bin/|uplink\.goog|airlock-proxy"
    )

    for path in PROJECT_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {".git", ".venv", "__pycache__", ".pytest_cache"} for part in path.parts):
            continue
        if path.suffix not in {".py", ".json", ".md", ".tf", ".yml", ".yaml", ".toml", ".lock"}:
            continue
        if path.name == "test_agent_architecture.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not secret_pattern.search(text), f"Potential hardcoded secret found in {path}"
        assert not internal_pattern.search(text), f"Internal reference found in {path}"


def test_adk_multi_agent_topology_model_routing_and_app_configs():
    adk = pytest.importorskip("google.adk")
    assert adk is not None

    from fitfuel_coach.agent import build_app

    cfg = FitFuelSettings(otel_exporter="none")
    adk_app, agents = build_app(cfg)

    # Multi-agent pattern: Coordinator + 2 Specialists + Sequential Draft/Critic Pipeline
    sub_names = [a.name for a in agents["root_agent"].sub_agents]
    assert sub_names == ["nutrition_specialist", "workout_specialist", "weekly_plan_pipeline"]

    pipeline_steps = [a.name for a in agents["weekly_plan_pipeline"].sub_agents]
    assert pipeline_steps == ["weekly_plan_drafter", "plan_critic"]

    # Strategic Model Routing: Flash for Coordinator & Critic, Pro for Specialists & Drafter
    assert agents["root_agent"].model == "gemini-flash-latest"
    assert agents["plan_critic"].model == "gemini-flash-latest"
    assert agents["nutrition_specialist"].model == "gemini-pro-latest"
    assert agents["workout_specialist"].model == "gemini-pro-latest"
    assert agents["weekly_plan_drafter"].model == "gemini-pro-latest"

    # Compaction, HITL resumability, and global plugins configured on ADK App
    assert adk_app.events_compaction_config is not None
    assert adk_app.resumability_config is not None
    assert adk_app.resumability_config.is_resumable is True
    plugin_names = [p.name for p in adk_app.plugins]
    assert "fitfuel_safety_policy" in plugin_names
    assert "fitfuel_observability" in plugin_names
