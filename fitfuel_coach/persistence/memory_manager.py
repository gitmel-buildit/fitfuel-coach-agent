"""Non-blocking async long-term memory consolidation with mandatory PII scrubbing.

Consolidates durable athlete preferences, workout PRs, injury notes, and meal constraints
in background `asyncio.Task` workers so conversational responses are never blocked.

Backends:
- Vertex AI Memory Bank (`VertexAiMemoryBankService`) when `GOOGLE_GENAI_USE_VERTEXAI=TRUE`
  and `VERTEX_AGENT_ENGINE_ID` are set.
- Local persistent SQLite Memory Store (`fitfuel_memory.db`) for local development and tests.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fitfuel_coach.config.settings import FitFuelSettings, get_settings
from fitfuel_coach.observability.logging_setup import get_logger, log_event
from fitfuel_coach.observability.pii_redactor import PiiRedactor, get_pii_redactor
from fitfuel_coach.observability.tracing import get_tracer

_FACT_EXTRACTORS: list[tuple[str, re.Pattern[str]]] = [
    ("allergen_or_diet", re.compile(r"\b(allergic|allergen|dairy[- ]free|vegan|gluten[- ]free|hate[s]?|prefer[s]?)\b", re.I)),
    ("prep_constraint", re.compile(r"\b(\d+\s*(?:min|minute|minutes)|quick|no[- ]cook|air[- ]fryer)\b", re.I)),
    ("injury_or_readiness", re.compile(r"\b(knee|shoulder|back|wrist|sore|sleep|fatigue|pain|injury)\b", re.I)),
    ("training_progress", re.compile(r"\b(squat|bench|press|row|deadlift|pr|personal record|\d+\s*kg)\b", re.I)),
]


class LocalMemoryStore:
    """Persistent SQLite long-term memory bank used locally and in automated tests."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS consolidated_memories (
                    memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    athlete_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary_text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def insert_memory(
        self,
        *,
        athlete_id: str,
        session_id: str,
        category: str,
        summary_text: str,
    ) -> int:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO consolidated_memories "
                "(athlete_id, session_id, category, summary_text, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (athlete_id, session_id, category, summary_text, now),
            )
            return int(cur.lastrowid or 0)

    def search_memories(
        self,
        athlete_id: str,
        query: str = "",
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        terms = [t.lower() for t in re.findall(r"[a-z0-9]+", query)]
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM consolidated_memories WHERE athlete_id = ? "
                "ORDER BY memory_id DESC LIMIT ?",
                (athlete_id, max(limit * 3, 20)),
            ).fetchall()

        records = [dict(r) for r in rows]
        if not terms:
            return records[:limit]

        scored: list[tuple[int, dict[str, Any]]] = []
        for rec in records:
            haystack = f"{rec['category']} {rec['summary_text']}".lower()
            hits = sum(1 for t in terms if t in haystack)
            if hits > 0:
                scored.append((hits, rec))
        scored.sort(key=lambda pair: (pair[0], pair[1]["memory_id"]), reverse=True)
        return [rec for _, rec in scored[:limit]]


class AsyncMemoryConsolidator:
    """Schedules non-blocking background memory extraction, PII redaction, and persistence."""

    def __init__(
        self,
        settings: FitFuelSettings | None = None,
        redactor: PiiRedactor | None = None,
        local_store: LocalMemoryStore | None = None,
        vertex_memory_service: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._redactor = redactor or get_pii_redactor()
        self._local_store = local_store or LocalMemoryStore(self._settings.memory_db_path)
        self._vertex_memory_service = vertex_memory_service
        self._logger = get_logger("persistence.memory_manager")
        self._tracer = get_tracer("fitfuel_coach.persistence.memory_manager")
        self._pending_tasks: set[asyncio.Task[Any]] = set()

    def _get_vertex_memory_service(self) -> Any | None:
        if self._vertex_memory_service is not None:
            return self._vertex_memory_service
        if (
            self._settings.use_vertex_ai
            and self._settings.gcp_project_id
            and self._settings.vertex_agent_engine_id
        ):
            try:
                from google.adk.memory import VertexAiMemoryBankService

                self._vertex_memory_service = VertexAiMemoryBankService(
                    project=self._settings.gcp_project_id,
                    location=self._settings.gcp_region,
                    agent_engine_id=self._settings.vertex_agent_engine_id,
                )
            except Exception:
                return None
        return self._vertex_memory_service

    def extract_durable_facts(self, turn_text: str) -> list[tuple[str, str]]:
        """Extract categorized, PII-redacted durable memory snippets from a turn."""
        scrubbed = self._redactor.redact_text(turn_text).strip()
        if not scrubbed:
            return []

        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", scrubbed) if s.strip()]
        extracted: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()

        for sentence in sentences:
            for category, pattern in _FACT_EXTRACTORS:
                if pattern.search(sentence):
                    snippet = sentence[:240]
                    pair = (category, snippet)
                    if pair not in seen:
                        seen.add(pair)
                        extracted.append(pair)
                    break

        if not extracted and len(scrubbed) >= 12:
            extracted.append(("general_context", scrubbed[:240]))
        return extracted

    async def consolidate_turn(
        self,
        *,
        athlete_id: str,
        session_id: str,
        turn_text: str,
        adk_session: Any | None = None,
    ) -> list[int]:
        """Run PII redaction and persist extracted facts asynchronously."""
        with self._tracer.start_as_current_span("memory.consolidate_async") as span:
            span.set_attribute("fitfuel.athlete_id", athlete_id)
            span.set_attribute("fitfuel.session_id", session_id)

            facts = self.extract_durable_facts(turn_text)
            saved_ids: list[int] = []

            for category, summary_text in facts:
                mem_id = await asyncio.to_thread(
                    self._local_store.insert_memory,
                    athlete_id=athlete_id,
                    session_id=session_id,
                    category=category,
                    summary_text=summary_text,
                )
                saved_ids.append(mem_id)

            vertex_service = self._get_vertex_memory_service()
            if vertex_service is not None and adk_session is not None:
                await vertex_service.add_session_to_memory(adk_session)

            span.set_attribute("fitfuel.memories_saved", len(saved_ids))
            log_event(
                self._logger,
                "memory_consolidated_async",
                f"Consolidated {len(saved_ids)} redacted memory entries in background",
                athlete_id=athlete_id,
                session_id=session_id,
                memories_saved=len(saved_ids),
                vertex_memory_bank_enabled=vertex_service is not None,
            )
            return saved_ids

    def schedule_consolidation(
        self,
        *,
        athlete_id: str,
        session_id: str,
        turn_text: str,
        adk_session: Any | None = None,
    ) -> asyncio.Task[list[int]]:
        """Fire-and-forget background asyncio task so user responses return immediately."""
        task = asyncio.create_task(
            self.consolidate_turn(
                athlete_id=athlete_id,
                session_id=session_id,
                turn_text=turn_text,
                adk_session=adk_session,
            ),
            name=f"memory_consolidate_{session_id}",
        )
        self._pending_tasks.add(task)

        def _on_done(done_task: asyncio.Task[Any]) -> None:
            self._pending_tasks.discard(done_task)
            if not done_task.cancelled() and done_task.exception() is not None:
                log_event(
                    self._logger,
                    "memory_consolidation_error",
                    f"Async memory consolidation failed: {done_task.exception()}",
                    level=logging.ERROR,
                    athlete_id=athlete_id,
                    session_id=session_id,
                )

        task.add_done_callback(_on_done)
        return task

    async def flush(self) -> None:
        """Await all currently scheduled background consolidation tasks."""
        if not self._pending_tasks:
            return
        await asyncio.gather(*list(self._pending_tasks), return_exceptions=True)

    def search(self, athlete_id: str, query: str = "", limit: int = 5) -> list[dict[str, Any]]:
        """Query persisted redacted memories for an athlete."""
        return self._local_store.search_memories(athlete_id=athlete_id, query=query, limit=limit)


_MEMORY_CONSOLIDATOR: AsyncMemoryConsolidator | None = None


def get_memory_consolidator() -> AsyncMemoryConsolidator:
    """Return the singleton AsyncMemoryConsolidator."""
    global _MEMORY_CONSOLIDATOR
    if _MEMORY_CONSOLIDATOR is None:
        _MEMORY_CONSOLIDATOR = AsyncMemoryConsolidator()
    return _MEMORY_CONSOLIDATOR


def reset_memory_consolidator(
    db_path: Path | str | None = None,
    redactor: PiiRedactor | None = None,
) -> AsyncMemoryConsolidator:
    """Reset the singleton consolidator (primarily for isolated tests)."""
    global _MEMORY_CONSOLIDATOR
    settings = get_settings()
    store = LocalMemoryStore(db_path or settings.memory_db_path)
    _MEMORY_CONSOLIDATOR = AsyncMemoryConsolidator(
        settings=settings,
        redactor=redactor,
        local_store=store,
    )
    return _MEMORY_CONSOLIDATOR


async def schedule_async_memory_consolidation(callback_context: Any) -> None:
    """ADK `after_agent_callback` that kicks off non-blocking memory consolidation."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None

    state = getattr(callback_context, "state", {}) or {}
    athlete_id = str(state.get("athlete_id", "athlete_alex"))
    session = getattr(callback_context, "_invocation_context", None)
    adk_session = getattr(session, "session", None) if session is not None else None
    session_id = str(getattr(adk_session, "id", getattr(callback_context, "invocation_id", "local")))

    user_content = getattr(callback_context, "user_content", None)
    parts = getattr(user_content, "parts", None) if user_content is not None else None
    texts = [getattr(p, "text", "") for p in (parts or []) if getattr(p, "text", None)]
    turn_text = "\n".join(texts).strip()
    if not turn_text:
        return None

    consolidator = get_memory_consolidator()
    consolidator.schedule_consolidation(
        athlete_id=athlete_id,
        session_id=session_id,
        turn_text=turn_text,
        adk_session=adk_session,
    )
    return None
