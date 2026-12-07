"""Tests for Tool & Interface Design (schemas, docstrings, guided errors) and HITL hooks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from fitfuel_coach.persistence.store import reset_repository
from fitfuel_coach.tools import (
    calculate_daily_macro_targets,
    commit_weekly_training_schedule,
    generate_progressive_overload_recommendation,
    get_athlete_profile_and_readiness,
    log_completed_workout_set,
    search_quick_high_protein_recipes,
    submit_grocery_cart_order,
    swap_exercise_for_injury_or_equipment,
    swap_recipe_ingredient_for_allergy,
    update_athlete_constraints_and_goals,
)


@dataclass
class FakeToolConfirmation:
    confirmed: bool
    payload: dict[str, Any] | None = None


class FakeToolContext:
    """Minimal stand-in for ADK ToolContext verifying request_confirmation calls."""

    def __init__(self, confirmation: FakeToolConfirmation | None = None) -> None:
        self.tool_confirmation = confirmation
        self.requested_hints: list[str] = []
        self.requested_payloads: list[dict[str, Any]] = []

    def request_confirmation(self, *, hint: str, payload: dict[str, Any] | None = None) -> None:
        self.requested_hints.append(hint)
        self.requested_payloads.append(payload or {})


@pytest.fixture(autouse=True)
def isolated_repo(tmp_path: Path):
    return reset_repository(tmp_path / "test_store.db")


def test_all_tools_have_comprehensive_docstrings_and_specific_names():
    tools = [
        get_athlete_profile_and_readiness,
        update_athlete_constraints_and_goals,
        calculate_daily_macro_targets,
        search_quick_high_protein_recipes,
        swap_recipe_ingredient_for_allergy,
        submit_grocery_cart_order,
        log_completed_workout_set,
        generate_progressive_overload_recommendation,
        swap_exercise_for_injury_or_equipment,
        commit_weekly_training_schedule,
    ]
    for fn in tools:
        assert fn.__doc__ is not None and len(fn.__doc__) > 120
        assert "Args:" in fn.__doc__
        assert "Returns:" in fn.__doc__
        assert "_" in fn.__name__ and len(fn.__name__.split("_")) >= 3


def test_training_day_macros_and_calorie_floor_recovery():
    heavy = calculate_daily_macro_targets("athlete_alex", "heavy_lower")
    rest = calculate_daily_macro_targets("athlete_alex", "rest_day")
    assert heavy["status"] == "ok" and rest["status"] == "ok"
    assert heavy["target_calories"] > rest["target_calories"]
    assert heavy["protein_g"] == rest["protein_g"] == 155

    # Calorie floor violation returns guided recovery instructions instead of crashing
    unsafe = calculate_daily_macro_targets("athlete_sam", "rest_day", target_deficit_kcal=600)
    assert unsafe["status"] == "error"
    assert unsafe["error_code"] == "CALORIE_FLOOR_VIOLATION"
    assert "suggested_recovery_action" in unsafe and unsafe["suggested_recovery_action"]


def test_recipe_search_respects_allergens_and_provides_guided_recovery():
    ok = search_quick_high_protein_recipes(
        max_prep_minutes=15,
        min_protein_grams=40,
        excluded_allergens=["dairy", "tree_nuts"],
    )
    assert ok["status"] == "ok"
    assert ok["total_matches"] >= 2
    for rec in ok["recipes"]:
        assert rec["prep_minutes"] <= 15
        assert rec["protein_g"] >= 40
        assert "dairy" not in rec["allergens"]
        assert "tree_nuts" not in rec["allergens"]

    # Impossible constraint returns guided recovery instead of empty silent crash
    impossible = search_quick_high_protein_recipes(max_prep_minutes=5, min_protein_grams=70)
    assert impossible["status"] == "error"
    assert impossible["error_code"] == "NO_RECIPES_MATCH_CONSTRAINTS"
    assert "max_prep_minutes" in impossible["suggested_recovery_action"]
    assert len(impossible["valid_alternatives"]) >= 1


def test_allergy_swap_success_and_unswappable_core_ingredient_recovery():
    swapped = swap_recipe_ingredient_for_allergy("rec_chicken_pesto_quinoa_bowl", "tree_nuts")
    assert swapped["status"] == "ok"
    assert len(swapped["swaps_applied"]) == 1

    # Shellfish is the core protein of garlic shrimp pasta -> guided error recovery
    blocked = swap_recipe_ingredient_for_allergy("rec_garlic_shrimp_chickpea_pasta", "shellfish")
    assert blocked["status"] == "error"
    assert blocked["error_code"] == "CORE_INGREDIENT_NOT_SWAPPABLE"
    assert len(blocked["valid_alternatives"]) >= 1


def test_workout_logging_overload_and_injury_swaps():
    logged = log_completed_workout_set("athlete_alex", "ex_goblet_squat", 26.0, 10, 7.0)
    assert logged["status"] == "ok"
    assert logged["estimated_1rm_kg"] > 30.0

    rec = generate_progressive_overload_recommendation("athlete_alex", "ex_goblet_squat")
    assert rec["status"] == "ok"
    assert rec["recommended_weight_kg"] > 26.0
    assert rec["load_change_pct"] == 5.0

    # Contraindicated exercise for athlete_sam (knee_pain) returns guided swap hint
    contraindicated = generate_progressive_overload_recommendation(
        "athlete_sam", "ex_barbell_back_squat"
    )
    assert contraindicated["status"] == "error"
    assert contraindicated["error_code"] == "EXERCISE_CONTRAINDICATED_FOR_INJURY"

    swaps = swap_exercise_for_injury_or_equipment(
        "ex_barbell_back_squat",
        active_injuries=["knee_pain"],
        available_equipment=["dumbbells", "bodyweight"],
    )
    assert swaps["status"] == "ok"
    assert any(a["exercise_id"] == "ex_glute_bridge_march" for a in swaps["alternatives"])


def test_hitl_grocery_order_pause_reject_and_approve(isolated_repo):
    # Step 1: First call triggers explicit confirmation stop
    ctx_pause = FakeToolContext(confirmation=None)
    paused = submit_grocery_cart_order(
        athlete_id="athlete_alex",
        recipe_ids=["rec_turkey_taco_skillet"],
        servings_per_recipe=2,
        tool_context=ctx_pause,
    )
    assert paused["status"] == "pending_confirmation"
    assert paused["order_id"] is None
    assert len(ctx_pause.requested_hints) == 1
    assert isolated_repo.list_grocery_orders("athlete_alex") == []

    # Step 2: Human declines -> safely aborted, nothing saved
    ctx_reject = FakeToolContext(confirmation=FakeToolConfirmation(confirmed=False))
    rejected = submit_grocery_cart_order(
        athlete_id="athlete_alex",
        recipe_ids=["rec_turkey_taco_skillet"],
        servings_per_recipe=2,
        tool_context=ctx_reject,
    )
    assert rejected["status"] == "rejected"
    assert isolated_repo.list_grocery_orders("athlete_alex") == []

    # Step 3: Human approves -> persisted
    ctx_approve = FakeToolContext(confirmation=FakeToolConfirmation(confirmed=True))
    approved = submit_grocery_cart_order(
        athlete_id="athlete_alex",
        recipe_ids=["rec_turkey_taco_skillet"],
        servings_per_recipe=2,
        tool_context=ctx_approve,
    )
    assert approved["status"] == "confirmed"
    assert approved["order_id"].startswith("ord_")
    assert len(isolated_repo.list_grocery_orders("athlete_alex")) == 1


def test_hitl_training_schedule_warns_on_aggressive_load_jump(isolated_repo):
    ctx_pause = FakeToolContext(confirmation=None)
    paused = commit_weekly_training_schedule(
        athlete_id="athlete_alex",
        week_label="2026-W50",
        session_days=["Mon", "Wed", "Fri"],
        exercise_ids=["ex_goblet_squat", "ex_chest_supported_db_row"],
        load_increase_pct=15.0,
        tool_context=ctx_pause,
    )
    assert paused["status"] == "pending_confirmation"
    assert len(paused["safety_warnings"]) == 1
    assert len(ctx_pause.requested_hints) == 1

    ctx_approve = FakeToolContext(confirmation=FakeToolConfirmation(confirmed=True))
    committed = commit_weekly_training_schedule(
        athlete_id="athlete_alex",
        week_label="2026-W50",
        session_days=["Mon", "Wed", "Fri"],
        exercise_ids=["ex_goblet_squat", "ex_chest_supported_db_row"],
        load_increase_pct=5.0,
        tool_context=ctx_approve,
    )
    assert committed["status"] == "confirmed"
    assert committed["schedule_id"].startswith("sched_")
    assert len(isolated_repo.list_training_schedules("athlete_alex")) == 1
