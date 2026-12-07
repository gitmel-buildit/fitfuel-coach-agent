"""Strength and workout planning tools with persistent logging, injury swaps, and HITL."""

from typing import Any

from pydantic import ValidationError

from fitfuel_coach.config.settings import get_settings
from fitfuel_coach.persistence.store import get_repository
from fitfuel_coach.schemas.models import (
    EquipmentType,
    ExerciseMatch,
    ExerciseSwapInput,
    ExerciseSwapResult,
    InjuryType,
    OverloadRecommendationInput,
    OverloadRecommendationResult,
    ToolErrorResponse,
    TrainingScheduleCommitInput,
    TrainingScheduleCommitResult,
    WorkoutSetLogInput,
    WorkoutSetLogResult,
)

try:
    from google.adk.tools.tool_context import ToolContext
except ImportError:  # pragma: no cover - allows isolated non-ADK unit tests
    ToolContext = Any  # type: ignore[misc, assignment]


def _round_to_plate(weight_kg: float) -> float:
    """Round weight to the nearest practical 1.25 kg gym increment."""
    return round(round(weight_kg / 1.25) * 1.25, 2)


def log_completed_workout_set(
    athlete_id: str,
    exercise_id: str,
    weight_kg: float,
    reps: int,
    rpe: float,
) -> dict[str, Any]:
    """Record a completed resistance-training set in the persistent workout database.

    Use this tool whenever an athlete reports finishing a set so future progressive overload
    recommendations reflect real session history.

    Args:
        athlete_id: Unique synthetic athlete identifier (e.g., "athlete_alex").
        exercise_id: Catalog exercise identifier (e.g., "ex_goblet_squat").
        weight_kg: Load lifted in kilograms (0.0 for bodyweight up to 400.0).
        reps: Completed repetitions (1 to 50).
        rpe: Rate of Perceived Exertion on a 5.0-10.0 scale (8.0 = ~2 reps in reserve).

    Returns:
        A `WorkoutSetLogResult` with persisted `log_id` and estimated 1RM, or a
        `ToolErrorResponse` with valid exercise/athlete alternatives on failure.
    """
    repo = get_repository()
    if repo.get_athlete_profile(athlete_id) is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"Unknown athlete_id='{athlete_id}'.",
            suggested_recovery_action="Retry with an athlete_id from `valid_alternatives`.",
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    exercise = repo.get_exercise(exercise_id)
    if exercise is None:
        return ToolErrorResponse(
            error_code="EXERCISE_NOT_FOUND",
            reason=f"Unknown exercise_id='{exercise_id}'.",
            suggested_recovery_action=(
                "Use an exact exercise ID from `valid_alternatives` or call "
                "`swap_exercise_for_injury_or_equipment` to discover matching IDs."
            ),
            valid_alternatives=[e["exercise_id"] for e in repo.list_exercises()],
        ).model_dump(mode="json")

    try:
        req = WorkoutSetLogInput.model_validate(
            {
                "athlete_id": athlete_id,
                "exercise_id": exercise_id,
                "weight_kg": weight_kg,
                "reps": reps,
                "rpe": rpe,
            }
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_WORKOUT_LOG",
            reason=f"Workout set values out of valid bounds: {exc.errors()[0]['msg']}",
            suggested_recovery_action=(
                "Confirm weight_kg (0-400), reps (1-50), and rpe (5.0-10.0) with the athlete and retry."
            ),
            valid_alternatives=["weight_kg: 0..400", "reps: 1..50", "rpe: 5.0..10.0"],
        ).model_dump(mode="json")

    log_id, total_sets = repo.add_workout_log(
        athlete_id=req.athlete_id,
        exercise_id=req.exercise_id,
        weight_kg=req.weight_kg,
        reps=req.reps,
        rpe=req.rpe,
    )
    # Epley estimated 1RM formula
    est_1rm = round(req.weight_kg * (1.0 + req.reps / 30.0), 1) if req.weight_kg > 0 else 0.0

    return WorkoutSetLogResult(
        log_id=log_id,
        athlete_id=req.athlete_id,
        exercise_id=req.exercise_id,
        exercise_name=exercise["name"],
        weight_kg=req.weight_kg,
        reps=req.reps,
        rpe=req.rpe,
        estimated_1rm_kg=est_1rm,
        total_logged_sets_for_exercise=total_sets,
    ).model_dump(mode="json")


def generate_progressive_overload_recommendation(
    athlete_id: str,
    exercise_id: str,
) -> dict[str, Any]:
    """Compute a safe, readiness-aware progressive overload target from logged history.

    Inspects the athlete's most recent persisted set for the given exercise alongside their
    sleep readiness and active injuries to recommend a safe load or rep progression (never
    recommending unsafe >10% jumps).

    Args:
        athlete_id: Unique synthetic athlete identifier (e.g., "athlete_alex").
        exercise_id: Catalog exercise identifier (e.g., "ex_goblet_squat").

    Returns:
        An `OverloadRecommendationResult` with recommended weight, rep target, and readiness
        rationale, or a `ToolErrorResponse` if the exercise is contraindicated for an active
        injury or unknown.
    """
    repo = get_repository()
    profile = repo.get_athlete_profile(athlete_id)
    if profile is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"Unknown athlete_id='{athlete_id}'.",
            suggested_recovery_action="Retry with an athlete_id from `valid_alternatives`.",
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    try:
        OverloadRecommendationInput.model_validate(
            {"athlete_id": athlete_id, "exercise_id": exercise_id}
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_OVERLOAD_INPUT",
            reason=f"Invalid overload request: {exc.errors()[0]['msg']}",
            suggested_recovery_action="Provide valid athlete_id and exercise_id strings.",
            valid_alternatives=[e["exercise_id"] for e in repo.list_exercises()[:5]],
        ).model_dump(mode="json")

    exercise = repo.get_exercise(exercise_id)
    if exercise is None:
        return ToolErrorResponse(
            error_code="EXERCISE_NOT_FOUND",
            reason=f"Unknown exercise_id='{exercise_id}'.",
            suggested_recovery_action="Retry with a catalog exercise_id from `valid_alternatives`.",
            valid_alternatives=[e["exercise_id"] for e in repo.list_exercises()],
        ).model_dump(mode="json")

    active_injuries = set(profile.get("active_injuries", []))
    contraindications = active_injuries.intersection(exercise.get("contraindicated_injuries", []))
    if contraindications:
        return ToolErrorResponse(
            error_code="EXERCISE_CONTRAINDICATED_FOR_INJURY",
            reason=(
                f"'{exercise['name']}' is contraindicated for active injury "
                f"{sorted(contraindications)}."
            ),
            suggested_recovery_action=(
                f"Call `swap_exercise_for_injury_or_equipment(current_exercise_id='{exercise_id}', "
                f"active_injuries={sorted(active_injuries)}, "
                f"available_equipment={profile.get('available_equipment', [])})` to select a safe "
                "replacement before progressing load."
            ),
            valid_alternatives=[
                e["exercise_id"]
                for e in repo.list_exercises()
                if e["movement_pattern"] == exercise["movement_pattern"]
                and not active_injuries.intersection(e.get("contraindicated_injuries", []))
            ],
        ).model_dump(mode="json")

    logs = repo.get_recent_workout_logs(athlete_id, exercise_id=exercise_id, limit=3)
    sleep_hours = float(profile.get("sleep_hours_last_night", 7.5))

    if not logs:
        return OverloadRecommendationResult(
            athlete_id=athlete_id,
            exercise_id=exercise_id,
            exercise_name=exercise["name"],
            last_weight_kg=None,
            last_reps=None,
            last_rpe=None,
            recommended_weight_kg=None,
            recommended_rep_target=exercise["recommended_rep_range"],
            load_change_pct=0.0,
            readiness_adjustment="baseline_calibration",
            rationale=(
                f"No prior logged sets for {exercise['name']}. Start with 3 sets of "
                f"{exercise['recommended_rep_range']} reps at RPE 7.0-7.5 to establish a baseline."
            ),
        ).model_dump(mode="json")

    latest = logs[0]
    last_w = float(latest["weight_kg"])
    last_reps = int(latest["reps"])
    last_rpe = float(latest["rpe"])

    if sleep_hours < 6.0 or last_rpe >= 9.5:
        rec_w = _round_to_plate(last_w * 0.95) if last_w > 0 else 0.0
        pct = -5.0 if last_w > 0 else 0.0
        adjustment = "deload_due_to_fatigue"
        rationale = (
            f"Low sleep readiness ({sleep_hours}h) or maximal prior exertion (RPE {last_rpe}). "
            "Reduce load by ~5% and focus on crisp technique to protect recovery."
        )
    elif last_rpe <= 7.5:
        rec_w = _round_to_plate(last_w * 1.05) if last_w > 0 else 0.0
        pct = 5.0 if last_w > 0 else 0.0
        adjustment = "standard_load_progression"
        rationale = (
            f"Prior set ({last_w} kg x {last_reps} @ RPE {last_rpe}) had >= 2.5 reps in reserve "
            f"and solid sleep ({sleep_hours}h). Progress load safely by ~5%."
        )
    else:
        rec_w = last_w
        pct = 0.0
        adjustment = "rep_consolidation"
        rationale = (
            f"Prior set was challenging (RPE {last_rpe}). Hold {last_w} kg and aim for +1 clean "
            "rep before increasing load."
        )

    return OverloadRecommendationResult(
        athlete_id=athlete_id,
        exercise_id=exercise_id,
        exercise_name=exercise["name"],
        last_weight_kg=last_w,
        last_reps=last_reps,
        last_rpe=last_rpe,
        recommended_weight_kg=rec_w,
        recommended_rep_target=f"{last_reps}" if pct > 0 else f"{last_reps + 1}",
        load_change_pct=pct,
        readiness_adjustment=adjustment,
        rationale=rationale,
    ).model_dump(mode="json")


def swap_exercise_for_injury_or_equipment(
    current_exercise_id: str,
    active_injuries: list[str] | None = None,
    available_equipment: list[str] | None = None,
) -> dict[str, Any]:
    """Find biomechanically equivalent exercises that respect injuries and equipment limits.

    Matches the same movement pattern (e.g., quad_dominant, horizontal_push, hip_hinge) while
    excluding any exercise contraindicated for the athlete's injuries.

    Args:
        current_exercise_id: Exercise ID to replace (e.g., "ex_barbell_back_squat").
        active_injuries: Optional list of active injury enums (e.g., ["knee_pain"]).
        available_equipment: Optional list of available equipment enums (e.g., ["dumbbells",
            "bodyweight"]). If omitted, all equipment types are permitted.

    Returns:
        An `ExerciseSwapResult` listing safe alternative exercises, or a `ToolErrorResponse`
        suggesting equipment/pattern relaxations if no exact match exists.
    """
    repo = get_repository()
    current = repo.get_exercise(current_exercise_id)
    if current is None:
        return ToolErrorResponse(
            error_code="EXERCISE_NOT_FOUND",
            reason=f"Cannot swap unknown exercise_id='{current_exercise_id}'.",
            suggested_recovery_action="Retry with a valid exercise_id from `valid_alternatives`.",
            valid_alternatives=[e["exercise_id"] for e in repo.list_exercises()],
        ).model_dump(mode="json")

    try:
        req = ExerciseSwapInput.model_validate(
            {
                "current_exercise_id": current_exercise_id,
                "active_injuries": active_injuries or [],
                "available_equipment": available_equipment or [],
            }
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_SWAP_CONSTRAINTS",
            reason=f"Invalid injury or equipment enum: {exc.errors()[0]['msg']}",
            suggested_recovery_action=(
                "Use only supported injury and equipment values listed in `valid_alternatives`."
            ),
            valid_alternatives=[
                f"injuries={[i.value for i in InjuryType]}",
                f"equipment={[e.value for e in EquipmentType]}",
            ],
        ).model_dump(mode="json")

    injury_set = {i.value for i in req.active_injuries}
    equip_set = {e.value for e in req.available_equipment}
    pattern = current["movement_pattern"]

    alternatives: list[ExerciseMatch] = []
    for ex in repo.list_exercises():
        if ex["exercise_id"] == current_exercise_id:
            continue
        if ex["movement_pattern"] != pattern:
            continue
        if injury_set.intersection(ex.get("contraindicated_injuries", [])):
            continue
        if equip_set and not equip_set.intersection(ex.get("equipment", [])):
            continue
        alternatives.append(
            ExerciseMatch(
                exercise_id=ex["exercise_id"],
                name=ex["name"],
                movement_pattern=ex["movement_pattern"],
                primary_muscles=list(ex["primary_muscles"]),
                equipment=list(ex["equipment"]),
                recommended_sets=int(ex["recommended_sets"]),
                recommended_rep_range=ex["recommended_rep_range"],
                coaching_cue=ex["coaching_cue"],
            )
        )

    if not alternatives:
        return ToolErrorResponse(
            error_code="NO_SAFE_EXERCISE_SWAP_FOUND",
            reason=(
                f"No safe {pattern} replacement matched injuries={sorted(injury_set)} and "
                f"equipment={sorted(equip_set)}."
            ),
            suggested_recovery_action=(
                "Try adding 'bodyweight' or 'resistance_bands' to `available_equipment`, or "
                "temporarily pause this movement pattern and consult a licensed physical therapist "
                "if pain persists."
            ),
            valid_alternatives=["bodyweight", "resistance_bands", "ex_dead_bug_core"],
        ).model_dump(mode="json")

    return ExerciseSwapResult(
        replaced_exercise_id=current_exercise_id,
        movement_pattern=pattern,
        alternatives=alternatives,
    ).model_dump(mode="json")


def commit_weekly_training_schedule(
    athlete_id: str,
    week_label: str,
    session_days: list[str],
    exercise_ids: list[str],
    load_increase_pct: float = 2.5,
    tool_context: ToolContext = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Commit a structured weekly training schedule to the athlete's calendar/DB (HITL-gated).

    Overwriting an athlete's weekly training block — especially when increasing training load —
    is a high-stakes action that requires explicit Human-in-the-Loop confirmation via ADK
    `tool_context.request_confirmation(...)`.

    Args:
        athlete_id: Unique synthetic athlete identifier (e.g., "athlete_alex").
        week_label: Label for the training week (e.g., "2026-W50" or "Week 1 - Hypertrophy").
        session_days: Non-empty list of training days (e.g., ["Mon", "Tue", "Thu", "Fri"]).
        exercise_ids: Non-empty list of valid catalog exercise IDs included in the block.
        load_increase_pct: Planned week-over-week intensity/volume change percentage (-20 to +25).
            Increases above 10% emit an explicit safety warning for human review.
        tool_context: ADK-injected ToolContext used to pause and resume HITL confirmation.

    Returns:
        A `TrainingScheduleCommitResult` with status `"pending_confirmation"`, `"confirmed"`,
        or `"rejected"`, or a `ToolErrorResponse` if any exercise is invalid or contraindicated.
    """
    repo = get_repository()
    profile = repo.get_athlete_profile(athlete_id)
    if profile is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"Unknown athlete_id='{athlete_id}'.",
            suggested_recovery_action="Retry with a valid athlete_id from `valid_alternatives`.",
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    try:
        req = TrainingScheduleCommitInput.model_validate(
            {
                "athlete_id": athlete_id,
                "week_label": week_label,
                "session_days": session_days,
                "exercise_ids": exercise_ids,
                "load_increase_pct": load_increase_pct,
            }
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_TRAINING_SCHEDULE",
            reason=f"Invalid training schedule arguments: {exc.errors()[0]['msg']}",
            suggested_recovery_action="Provide valid week_label, 1-7 session_days, and load_increase_pct between -20 and 25.",
            valid_alternatives=["session_days=['Mon','Wed','Fri']", "load_increase_pct=2.5"],
        ).model_dump(mode="json")

    active_injuries = set(profile.get("active_injuries", []))
    missing: list[str] = []
    injury_conflicts: list[str] = []

    for ex_id in req.exercise_ids:
        ex = repo.get_exercise(ex_id)
        if ex is None:
            missing.append(ex_id)
            continue
        conflict = active_injuries.intersection(ex.get("contraindicated_injuries", []))
        if conflict:
            injury_conflicts.append(f"{ex_id} conflicts with {sorted(conflict)}")

    if missing:
        return ToolErrorResponse(
            error_code="EXERCISE_NOT_FOUND",
            reason=f"Schedule contains unknown exercise_ids: {missing}",
            suggested_recovery_action="Replace invalid IDs with catalog IDs from `valid_alternatives`.",
            valid_alternatives=[e["exercise_id"] for e in repo.list_exercises()],
        ).model_dump(mode="json")

    if injury_conflicts:
        return ToolErrorResponse(
            error_code="INJURY_SAFETY_BLOCK",
            reason=f"Cannot commit schedule with injury conflicts: {injury_conflicts}",
            suggested_recovery_action=(
                "Run `swap_exercise_for_injury_or_equipment` for every conflicting exercise before "
                "calling `commit_weekly_training_schedule`."
            ),
            valid_alternatives=[
                e["exercise_id"]
                for e in repo.list_exercises()
                if not active_injuries.intersection(e.get("contraindicated_injuries", []))
            ],
        ).model_dump(mode="json")

    settings = get_settings()
    warnings: list[str] = []
    if req.load_increase_pct > settings.max_auto_overload_increase_pct:
        warnings.append(
            f"Aggressive load jump (+{req.load_increase_pct:.1f}%) exceeds the standard "
            f"{settings.max_auto_overload_increase_pct:.1f}% progressive overload guideline."
        )

    # ------------------------------------------------------------------
    # Explicit Human-in-the-Loop (HITL) Confirmation Stop
    # ------------------------------------------------------------------
    tool_confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context else None
    if tool_confirmation is None:
        warning_suffix = f" WARNINGS: {'; '.join(warnings)}" if warnings else ""
        hint = (
            f"Human approval required: Commit training schedule '{req.week_label}' for "
            f"{athlete_id} on {req.session_days} ({len(req.exercise_ids)} exercises, "
            f"load delta {req.load_increase_pct:+.1f}%).{warning_suffix}"
        )
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=hint,
                payload={
                    "athlete_id": athlete_id,
                    "week_label": req.week_label,
                    "session_days": req.session_days,
                    "exercise_ids": req.exercise_ids,
                    "load_increase_pct": req.load_increase_pct,
                    "safety_warnings": warnings,
                },
            )
        return TrainingScheduleCommitResult(
            status="pending_confirmation",
            schedule_id=None,
            athlete_id=athlete_id,
            week_label=req.week_label,
            session_days=req.session_days,
            exercise_ids=req.exercise_ids,
            load_increase_pct=req.load_increase_pct,
            safety_warnings=warnings,
            message=f"Paused for human confirmation. {hint}",
        ).model_dump(mode="json")

    if not getattr(tool_confirmation, "confirmed", False):
        return TrainingScheduleCommitResult(
            status="rejected",
            schedule_id=None,
            athlete_id=athlete_id,
            week_label=req.week_label,
            session_days=req.session_days,
            exercise_ids=req.exercise_ids,
            load_increase_pct=req.load_increase_pct,
            safety_warnings=warnings,
            message="Training schedule commit cancelled: human declined confirmation.",
        ).model_dump(mode="json")

    payload = {
        "session_days": req.session_days,
        "exercise_ids": req.exercise_ids,
        "load_increase_pct": req.load_increase_pct,
        "safety_warnings": warnings,
    }
    schedule_id = repo.save_training_schedule(athlete_id, req.week_label, payload)
    return TrainingScheduleCommitResult(
        status="confirmed",
        schedule_id=schedule_id,
        athlete_id=athlete_id,
        week_label=req.week_label,
        session_days=req.session_days,
        exercise_ids=req.exercise_ids,
        load_increase_pct=req.load_increase_pct,
        safety_warnings=warnings,
        message=f"Confirmed and saved training schedule {schedule_id} for {req.week_label}.",
    ).model_dump(mode="json")
