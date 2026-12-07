"""Athlete profile and readiness tools with strict validation and guided error recovery."""

from typing import Any

from pydantic import ValidationError

from fitfuel_coach.persistence.store import get_repository
from fitfuel_coach.schemas.models import (
    Allergen,
    AthleteConstraintsUpdateInput,
    AthleteProfileResult,
    EquipmentType,
    GoalType,
    InjuryType,
    ToolErrorResponse,
)


def _compute_readiness_band(sleep_hours: float) -> str:
    if sleep_hours < 6.0:
        return "low"
    if sleep_hours < 7.2:
        return "moderate"
    return "high"


def get_athlete_profile_and_readiness(athlete_id: str) -> dict[str, Any]:
    """Retrieve a synthetic athlete's persistent profile, dietary/equipment constraints, and readiness.

    Use this tool before building meal plans or workout routines so all recommendations
    respect the athlete's protein targets, max cooking time, allergens, equipment, injuries,
    and sleep-based readiness band.

    Args:
        athlete_id: Unique synthetic athlete identifier (for example: "athlete_alex",
            "athlete_sam", or "athlete_jordan").

    Returns:
        A JSON-serializable dictionary matching `AthleteProfileResult` with targets,
        allergens, equipment, active injuries, and readiness band; or a `ToolErrorResponse`
        listing valid synthetic athlete IDs if the ID is not found.
    """
    repo = get_repository()
    profile = repo.get_athlete_profile(athlete_id)
    if profile is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"No synthetic athlete profile exists for athlete_id='{athlete_id}'.",
            suggested_recovery_action=(
                "Retry `get_athlete_profile_and_readiness` with one of the available synthetic "
                "athlete IDs listed in `valid_alternatives`, or ask the user which test persona "
                "they want to use."
            ),
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    recent_logs = repo.get_recent_workout_logs(athlete_id, limit=20)
    readiness_band = _compute_readiness_band(float(profile["sleep_hours_last_night"]))

    result = AthleteProfileResult(
        athlete_id=profile["athlete_id"],
        display_name=profile["display_name"],
        goal=GoalType(profile["goal"]),
        weight_kg=float(profile["weight_kg"]),
        daily_calorie_target=int(profile["daily_calorie_target"]),
        daily_protein_target_g=int(profile["daily_protein_target_g"]),
        max_meal_prep_minutes=int(profile["max_meal_prep_minutes"]),
        allergens=list(profile.get("allergens", [])),
        dietary_preferences=list(profile.get("dietary_preferences", [])),
        available_equipment=list(profile.get("available_equipment", [])),
        active_injuries=list(profile.get("active_injuries", [])),
        weekly_training_days=int(profile["weekly_training_days"]),
        sleep_hours_last_night=float(profile["sleep_hours_last_night"]),
        readiness_band=readiness_band,  # type: ignore[arg-type]
        recent_workout_count=len(recent_logs),
    )
    return result.model_dump(mode="json")


def update_athlete_constraints_and_goals(
    athlete_id: str,
    goal: str | None = None,
    max_meal_prep_minutes: int | None = None,
    daily_protein_target_g: int | None = None,
    allergens: list[str] | None = None,
    available_equipment: list[str] | None = None,
    active_injuries: list[str] | None = None,
    sleep_hours_last_night: float | None = None,
) -> dict[str, Any]:
    """Persist updates to an athlete's goals, prep-time cap, allergens, equipment, injuries, or sleep.

    Updates are written to the persistent SQLite profile store so future turns and sessions
    reflect the athlete's latest constraints.

    Args:
        athlete_id: Unique synthetic athlete identifier (e.g., "athlete_alex").
        goal: Optional training/nutrition goal. One of: "fat_loss", "lean_muscle",
            "maintenance", "strength".
        max_meal_prep_minutes: Optional maximum meal preparation time in minutes (3 to 90).
        daily_protein_target_g: Optional daily protein target in grams (60 to 300).
        allergens: Optional full list of allergens to exclude (e.g., ["dairy", "tree_nuts"]).
        available_equipment: Optional full list of available equipment (e.g., ["dumbbells", "bench"]).
        active_injuries: Optional full list of active injuries (e.g., ["knee_pain"]).
        sleep_hours_last_night: Optional hours of sleep last night (2.0 to 14.0) for readiness.

    Returns:
        Updated `AthleteProfileResult` dictionary, or a `ToolErrorResponse` with valid enum
        alternatives if validation fails.
    """
    repo = get_repository()
    existing = repo.get_athlete_profile(athlete_id)
    if existing is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"Cannot update unknown athlete_id='{athlete_id}'.",
            suggested_recovery_action=(
                "Use an existing synthetic athlete ID from `valid_alternatives` before updating."
            ),
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    try:
        validated = AthleteConstraintsUpdateInput.model_validate(
            {
                "athlete_id": athlete_id,
                "goal": goal,
                "max_meal_prep_minutes": max_meal_prep_minutes,
                "daily_protein_target_g": daily_protein_target_g,
                "allergens": allergens,
                "available_equipment": available_equipment,
                "active_injuries": active_injuries,
                "sleep_hours_last_night": sleep_hours_last_night,
            }
        )
    except ValidationError as exc:
        valid_hints = [
            f"goals={[g.value for g in GoalType]}",
            f"allergens={[a.value for a in Allergen]}",
            f"equipment={[e.value for e in EquipmentType]}",
            f"injuries={[i.value for i in InjuryType]}",
        ]
        return ToolErrorResponse(
            error_code="INVALID_CONSTRAINT_INPUT",
            reason=f"Invalid athlete constraint values: {exc.errors()[0]['msg']}",
            suggested_recovery_action=(
                "Correct the invalid parameter using only the enum values and bounds in "
                "`valid_alternatives`, then retry `update_athlete_constraints_and_goals`."
            ),
            valid_alternatives=valid_hints,
        ).model_dump(mode="json")

    updated = dict(existing)
    if validated.goal is not None:
        updated["goal"] = validated.goal.value
    if validated.max_meal_prep_minutes is not None:
        updated["max_meal_prep_minutes"] = validated.max_meal_prep_minutes
    if validated.daily_protein_target_g is not None:
        updated["daily_protein_target_g"] = validated.daily_protein_target_g
    if validated.allergens is not None:
        updated["allergens"] = [a.value for a in validated.allergens]
    if validated.available_equipment is not None:
        updated["available_equipment"] = [e.value for e in validated.available_equipment]
    if validated.active_injuries is not None:
        updated["active_injuries"] = [i.value for i in validated.active_injuries]
    if validated.sleep_hours_last_night is not None:
        updated["sleep_hours_last_night"] = validated.sleep_hours_last_night

    repo.upsert_athlete_profile(athlete_id, updated)
    return get_athlete_profile_and_readiness(athlete_id)
