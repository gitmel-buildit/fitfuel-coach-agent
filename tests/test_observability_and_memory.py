"""Tests for structured JSON logging, intent-vs-outcome capture, OTel tracing, and async memory."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fitfuel_coach.config.settings import FitFuelSettings
from fitfuel_coach.observability.logging_setup import configure_structured_logging
from fitfuel_coach.observability.tracing import (
    OTEL_AVAILABLE,
    configure_tracing,
    get_memory_exporter,
)
from fitfuel_coach.persistence.memory_manager import AsyncMemoryConsolidator, LocalMemoryStore
from fitfuel_coach.persistence.store import FitFuelRepository
from fitfuel_coach.plugins.observability_plugin import ObservabilityPlugin


@pytest.mark.asyncio
async def test_observability_plugin_logs_redacted_json_intent_and_outcome_with_traces():
    stream = io.StringIO()
    settings = FitFuelSettings(otel_exporter="memory", log_level="INFO")
    configure_tracing(settings, force_reconfigure=True)
    configure_structured_logging(settings, stream=stream)

    plugin = ObservabilityPlugin()
    tool = SimpleNamespace(name="search_quick_high_protein_recipes")
    ctx = SimpleNamespace(
        agent_name="nutrition_specialist",
        invocation_id="inv_test_1",
        function_call_id="fc_1",
    )

    await plugin.before_tool_callback(
        tool=tool,
        tool_args={"max_prep_minutes": 15, "email": "private@example.com"},
        tool_context=ctx,
    )
    await plugin.after_tool_callback(
        tool=tool,
        tool_args={"max_prep_minutes": 15, "email": "private@example.com"},
        tool_context=ctx,
        result={"status": "ok", "total_matches": 3},
    )

    lines = [line for line in stream.getvalue().strip().splitlines() if line]
    assert len(lines) >= 2
    parsed = [json.loads(line) for line in lines]

    intent_log = next(rec for rec in parsed if rec["event"] == "tool_intent")
    outcome_log = next(rec for rec in parsed if rec["event"] == "tool_outcome")

    assert intent_log["severity"] == "INFO"
    assert intent_log["metadata"]["intended_action"] == "search_quick_high_protein_recipes"
    assert intent_log["metadata"]["intended_args"]["email"] == "[REDACTED]"
    assert "private@example.com" not in stream.getvalue()

    assert outcome_log["metadata"]["actual_status"] == "ok"
    assert outcome_log["metadata"]["intent_outcome_aligned"] is True
    assert outcome_log["metadata"]["latency_ms"] >= 0.0

    if OTEL_AVAILABLE:
        exporter = get_memory_exporter()
        assert exporter is not None
        spans = exporter.get_finished_spans()
        assert any(s.name == "tool.search_quick_high_protein_recipes" for s in spans)


def test_persistent_repository_survives_reinstantiation(tmp_path: Path):
    db_file = tmp_path / "persist_check.db"
    repo_first = FitFuelRepository(db_file)
    repo_first.add_workout_log(
        athlete_id="athlete_alex",
        exercise_id="ex_goblet_squat",
        weight_kg=30.0,
        reps=10,
        rpe=8.0,
    )

    # New instance pointing at same SQLite DB verifies durable persistence across restarts
    repo_second = FitFuelRepository(db_file)
    logs = repo_second.get_recent_workout_logs("athlete_alex", "ex_goblet_squat")
    assert logs[0]["weight_kg"] == 30.0


@pytest.mark.asyncio
async def test_async_memory_consolidator_runs_non_blocking_and_redacts_pii(tmp_path: Path):
    store = LocalMemoryStore(tmp_path / "memory.db")
    consolidator = AsyncMemoryConsolidator(local_store=store)

    task = consolidator.schedule_consolidation(
        athlete_id="athlete_alex",
        session_id="sess_42",
        turn_text=(
            "My email is alex.private@example.com. I prefer 15 minute air-fryer meals "
            "and hit a new 30 kg goblet squat PR today."
        ),
    )
    assert not task.done()  # Scheduled asynchronously without blocking caller
    await consolidator.flush()
    assert task.done()

    memories = consolidator.search("athlete_alex", query="squat")
    assert len(memories) >= 1
    combined = " ".join(m["summary_text"] for m in memories)
    assert "alex.private@example.com" not in combined
    assert "[REDACTED_EMAIL]" in combined or "squat" in combined.lower()


@pytest.mark.asyncio
async def test_adk_database_session_service_persists_state(tmp_path: Path):
    pytest.importorskip("google.adk.sessions")
    from fitfuel_coach.persistence.session_factory import create_session_service

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'adk_sessions.db'}"
    cfg = FitFuelSettings(session_db_url=db_url, use_vertex_ai=False, use_secret_manager=False)

    svc1 = create_session_service(settings=cfg)
    created = await svc1.create_session(
        app_name="fitfuel_coach",
        user_id="athlete_alex",
        session_id="sess_persist_1",
        state={"athlete_id": "athlete_alex", "last_focus": "high_protein_dinner"},
    )
    assert created.id == "sess_persist_1"

    svc2 = create_session_service(settings=cfg)
    loaded = await svc2.get_session(
        app_name="fitfuel_coach",
        user_id="athlete_alex",
        session_id="sess_persist_1",
    )
    assert loaded is not None
    assert loaded.state["last_focus"] == "high_protein_dinner"
