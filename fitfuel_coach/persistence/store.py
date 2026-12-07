"""Persistent SQLite repository with lightweight TF-IDF vector search and Vertex AI Search hook.

Stores synthetic athlete profiles, workout history, grocery orders, and training blocks
across restarts, and provides cosine-similarity semantic retrieval over the synthetic
recipe and exercise catalogs.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from fitfuel_coach.config.settings import get_settings
from fitfuel_coach.data import load_json_dataset

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return TOKEN_PATTERN.findall(text.lower())


class SemanticIndex:
    """In-process TF-IDF cosine vector index backed by persisted SQLite catalog rows."""

    def __init__(self, documents: dict[str, str]) -> None:
        self._doc_tokens: dict[str, Counter[str]] = {
            doc_id: Counter(_tokenize(text)) for doc_id, text in documents.items()
        }
        doc_count = max(len(self._doc_tokens), 1)
        df: Counter[str] = Counter()
        for counts in self._doc_tokens.values():
            df.update(counts.keys())
        self._idf: dict[str, float] = {
            term: math.log((1 + doc_count) / (1 + freq)) + 1.0 for term, freq in df.items()
        }
        self._vectors: dict[str, dict[str, float]] = {
            doc_id: self._to_tfidf(counts) for doc_id, counts in self._doc_tokens.items()
        }

    def _to_tfidf(self, counts: Counter[str]) -> dict[str, float]:
        vec = {term: tf * self._idf.get(term, 1.0) for term, tf in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {term: val / norm for term, val in vec.items()}

    def score(self, query: str) -> dict[str, float]:
        q_counts = Counter(_tokenize(query))
        if not q_counts:
            return {doc_id: 1.0 for doc_id in self._vectors}
        q_vec = self._to_tfidf(q_counts)
        scores: dict[str, float] = {}
        for doc_id, d_vec in self._vectors.items():
            dot = sum(q_val * d_vec.get(term, 0.0) for term, q_val in q_vec.items())
            scores[doc_id] = round(min(max(dot, 0.0), 1.0), 4)
        return scores


class RetrievalAdapterProtocol(Protocol):
    """Interface allowing drop-in replacement with Vertex AI Search / Vector Search."""

    def rank_recipes(self, query: str) -> dict[str, float]: ...
    def rank_exercises(self, query: str) -> dict[str, float]: ...


class FitFuelRepository:
    """SQLite-backed persistent store for athlete state, logs, orders, and synthetic catalogs."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_if_empty()
        self._recipe_index = self._build_recipe_index()
        self._exercise_index = self._build_exercise_index()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS athlete_profiles (
                    athlete_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recipes (
                    recipe_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS exercises (
                    exercise_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS workout_logs (
                    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    athlete_id TEXT NOT NULL,
                    exercise_id TEXT NOT NULL,
                    weight_kg REAL NOT NULL,
                    reps INTEGER NOT NULL,
                    rpe REAL NOT NULL,
                    logged_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS grocery_orders (
                    order_id TEXT PRIMARY KEY,
                    athlete_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS training_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    athlete_id TEXT NOT NULL,
                    week_label TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _seed_if_empty(self) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0:
                for recipe in load_json_dataset("synthetic_recipes.json"):
                    conn.execute(
                        "INSERT INTO recipes (recipe_id, payload_json) VALUES (?, ?)",
                        (recipe["recipe_id"], json.dumps(recipe)),
                    )

            if conn.execute("SELECT COUNT(*) FROM exercises").fetchone()[0] == 0:
                for exercise in load_json_dataset("synthetic_exercises.json"):
                    conn.execute(
                        "INSERT INTO exercises (exercise_id, payload_json) VALUES (?, ?)",
                        (exercise["exercise_id"], json.dumps(exercise)),
                    )

            if conn.execute("SELECT COUNT(*) FROM athlete_profiles").fetchone()[0] == 0:
                for persona in load_json_dataset("synthetic_personas.json"):
                    conn.execute(
                        "INSERT INTO athlete_profiles (athlete_id, payload_json, updated_at) "
                        "VALUES (?, ?, ?)",
                        (persona["athlete_id"], json.dumps(persona), now),
                    )
                # Seed a couple of synthetic workout sets for progressive overload demos
                seed_logs = [
                    ("athlete_alex", "ex_goblet_squat", 24.0, 10, 7.5),
                    ("athlete_alex", "ex_neutral_grip_db_floor_press", 20.0, 10, 7.5),
                    ("athlete_alex", "ex_chest_supported_db_row", 18.0, 12, 7.0),
                    ("athlete_jordan", "ex_barbell_back_squat", 100.0, 8, 8.0),
                ]
                for athlete_id, exercise_id, weight_kg, reps, rpe in seed_logs:
                    conn.execute(
                        "INSERT INTO workout_logs "
                        "(athlete_id, exercise_id, weight_kg, reps, rpe, logged_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (athlete_id, exercise_id, weight_kg, reps, rpe, now),
                    )

    def _build_recipe_index(self) -> SemanticIndex:
        docs: dict[str, str] = {}
        for recipe in self.list_recipes():
            ingredient_names = " ".join(i["name"] for i in recipe["ingredients"])
            diet_tags = " ".join(recipe.get("diet_tags", []))
            docs[recipe["recipe_id"]] = (
                f"{recipe['name']} {recipe['meal_type']} {diet_tags} {ingredient_names}"
            )
        return SemanticIndex(docs)

    def _build_exercise_index(self) -> SemanticIndex:
        docs: dict[str, str] = {}
        for ex in self.list_exercises():
            muscles = " ".join(ex["primary_muscles"])
            equip = " ".join(ex["equipment"])
            docs[ex["exercise_id"]] = (
                f"{ex['name']} {ex['movement_pattern']} {muscles} {equip} {ex['coaching_cue']}"
            )
        return SemanticIndex(docs)

    # ------------------------------------------------------------------
    # Athlete Profiles
    # ------------------------------------------------------------------

    def list_athlete_ids(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT athlete_id FROM athlete_profiles ORDER BY athlete_id"
            ).fetchall()
        return [str(r["athlete_id"]) for r in rows]

    def get_athlete_profile(self, athlete_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM athlete_profiles WHERE athlete_id = ?",
                (athlete_id,),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def upsert_athlete_profile(self, athlete_id: str, profile: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO athlete_profiles (athlete_id, payload_json, updated_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(athlete_id) DO UPDATE SET payload_json=excluded.payload_json, "
                "updated_at=excluded.updated_at",
                (athlete_id, json.dumps(profile), now),
            )
        return profile

    # ------------------------------------------------------------------
    # Recipes & Semantic Ranking
    # ------------------------------------------------------------------

    def list_recipes(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload_json FROM recipes ORDER BY recipe_id").fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def get_recipe(self, recipe_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM recipes WHERE recipe_id = ?", (recipe_id,)
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def rank_recipes(self, query: str) -> dict[str, float]:
        return self._recipe_index.score(query)

    # ------------------------------------------------------------------
    # Exercises & Workout Logs
    # ------------------------------------------------------------------

    def list_exercises(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload_json FROM exercises ORDER BY exercise_id").fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def get_exercise(self, exercise_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM exercises WHERE exercise_id = ?", (exercise_id,)
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def rank_exercises(self, query: str) -> dict[str, float]:
        return self._exercise_index.score(query)

    def add_workout_log(
        self,
        *,
        athlete_id: str,
        exercise_id: str,
        weight_kg: float,
        reps: int,
        rpe: float,
    ) -> tuple[int, int]:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO workout_logs "
                "(athlete_id, exercise_id, weight_kg, reps, rpe, logged_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (athlete_id, exercise_id, weight_kg, reps, rpe, now),
            )
            log_id = int(cur.lastrowid or 0)
            total = conn.execute(
                "SELECT COUNT(*) FROM workout_logs WHERE athlete_id = ? AND exercise_id = ?",
                (athlete_id, exercise_id),
            ).fetchone()[0]
        return log_id, int(total)

    def get_recent_workout_logs(
        self, athlete_id: str, exercise_id: str | None = None, limit: int = 10
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if exercise_id:
                rows = conn.execute(
                    "SELECT * FROM workout_logs WHERE athlete_id = ? AND exercise_id = ? "
                    "ORDER BY log_id DESC LIMIT ?",
                    (athlete_id, exercise_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workout_logs WHERE athlete_id = ? ORDER BY log_id DESC LIMIT ?",
                    (athlete_id, limit),
                ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # HITL Committed Side Effects (Grocery Orders & Training Schedules)
    # ------------------------------------------------------------------

    def save_grocery_order(self, athlete_id: str, payload: dict[str, Any]) -> str:
        order_id = f"ord_{uuid.uuid4().hex[:10]}"
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO grocery_orders (order_id, athlete_id, payload_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (order_id, athlete_id, json.dumps(payload), now),
            )
        return order_id

    def list_grocery_orders(self, athlete_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT order_id, payload_json, created_at FROM grocery_orders "
                "WHERE athlete_id = ? ORDER BY created_at DESC",
                (athlete_id,),
            ).fetchall()
        return [
            {
                "order_id": r["order_id"],
                "created_at": r["created_at"],
                **json.loads(r["payload_json"]),
            }
            for r in rows
        ]

    def save_training_schedule(
        self, athlete_id: str, week_label: str, payload: dict[str, Any]
    ) -> str:
        schedule_id = f"sched_{uuid.uuid4().hex[:10]}"
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO training_schedules "
                "(schedule_id, athlete_id, week_label, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (schedule_id, athlete_id, week_label, json.dumps(payload), now),
            )
        return schedule_id

    def list_training_schedules(self, athlete_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT schedule_id, week_label, payload_json, created_at FROM training_schedules "
                "WHERE athlete_id = ? ORDER BY created_at DESC",
                (athlete_id,),
            ).fetchall()
        return [
            {
                "schedule_id": r["schedule_id"],
                "week_label": r["week_label"],
                "created_at": r["created_at"],
                **json.loads(r["payload_json"]),
            }
            for r in rows
        ]


_REPOSITORY_SINGLETON: FitFuelRepository | None = None


def get_repository() -> FitFuelRepository:
    """Return the active persistent FitFuelRepository singleton."""
    global _REPOSITORY_SINGLETON
    if _REPOSITORY_SINGLETON is None:
        settings = get_settings()
        _REPOSITORY_SINGLETON = FitFuelRepository(settings.store_db_path)
    return _REPOSITORY_SINGLETON


def reset_repository(db_path: Path | str | None = None) -> FitFuelRepository:
    """Re-initialize the repository singleton (primarily for isolated tests)."""
    global _REPOSITORY_SINGLETON
    target = Path(db_path) if db_path is not None else get_settings().store_db_path
    _REPOSITORY_SINGLETON = FitFuelRepository(target)
    return _REPOSITORY_SINGLETON
