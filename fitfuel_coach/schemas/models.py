"""Strict Pydantic v2 input/output schemas and structured error recovery contracts.

All domain tools validate arguments against these schemas and return JSON-serializable
models so LLM tool invocations remain tightly constrained and deterministic.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class GoalType(StrEnum):
    FAT_LOSS = "fat_loss"
    LEAN_MUSCLE = "lean_muscle"
    MAINTENANCE = "maintenance"
    STRENGTH = "strength"


class ActivityLevel(StrEnum):
    SEDENTARY = "sedentary"
    LIGHT = "light"
    MODERATE = "moderate"
    ACTIVE = "active"


class MealType(StrEnum):
    BREAKFAST = "breakfast"
    LUNCH = "lunch"
    DINNER = "dinner"
    SNACK = "snack"


class Allergen(StrEnum):
    DAIRY = "dairy"
    EGGS = "eggs"
    FISH = "fish"
    GLUTEN = "gluten"
    PEANUTS = "peanuts"
    SESAME = "sesame"
    SHELLFISH = "shellfish"
    SOY = "soy"
    TREE_NUTS = "tree_nuts"


class EquipmentType(StrEnum):
    BARBELL = "barbell"
    BENCH = "bench"
    BODYWEIGHT = "bodyweight"
    CABLES = "cables"
    DUMBBELLS = "dumbbells"
    KETTLEBELL = "kettlebell"
    PULLUP_BAR = "pullup_bar"
    RESISTANCE_BANDS = "resistance_bands"
    SQUAT_RACK = "squat_rack"


class InjuryType(StrEnum):
    KNEE_PAIN = "knee_pain"
    ACUTE_KNEE_TEAR = "acute_knee_tear"
    LOWER_BACK_STRAIN = "lower_back_strain"
    SHOULDER_IMPINGEMENT = "shoulder_impingement"
    WRIST_PAIN = "wrist_pain"


class TrainingDayType(StrEnum):
    HEAVY_LOWER = "heavy_lower"
    UPPER_HYPERTROPHY = "upper_hypertrophy"
    FULL_BODY = "full_body"
    ACTIVE_RECOVERY = "active_recovery"
    REST_DAY = "rest_day"


class ToolErrorResponse(BaseModel):
    """Structured recovery payload returned to the LLM instead of raising raw exceptions."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Machine-readable error identifier.")
    reason: str = Field(..., description="Clear human-readable explanation of what failed.")
    suggested_recovery_action: str = Field(
        ...,
        description="Actionable recovery instruction telling the LLM how to correct its next call.",
    )
    valid_alternatives: list[str] = Field(
        default_factory=list,
        description="Valid enum values, IDs, or near-miss options to guide recovery.",
    )


# ---------------------------------------------------------------------------
# Athlete Profile Schemas
# ---------------------------------------------------------------------------


class AthleteConstraintsUpdateInput(BaseModel):
    """Validated input for updating an athlete's durable constraints and goals."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: str = Field(..., min_length=3, max_length=64)
    goal: GoalType | None = None
    max_meal_prep_minutes: int | None = Field(default=None, ge=3, le=90)
    daily_protein_target_g: int | None = Field(default=None, ge=60, le=300)
    allergens: list[Allergen] | None = None
    available_equipment: list[EquipmentType] | None = None
    active_injuries: list[InjuryType] | None = None
    sleep_hours_last_night: float | None = Field(default=None, ge=2.0, le=14.0)


class AthleteProfileResult(BaseModel):
    """Structured athlete profile and readiness summary."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    athlete_id: str
    display_name: str
    goal: GoalType
    weight_kg: float
    daily_calorie_target: int
    daily_protein_target_g: int
    max_meal_prep_minutes: int
    allergens: list[str]
    dietary_preferences: list[str]
    available_equipment: list[str]
    active_injuries: list[str]
    weekly_training_days: int
    sleep_hours_last_night: float
    readiness_band: Literal["low", "moderate", "high"]
    recent_workout_count: int


# ---------------------------------------------------------------------------
# Nutrition Schemas
# ---------------------------------------------------------------------------


class MacroTargetInput(BaseModel):
    """Validated input for calculating training-day-adjusted macro targets."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: str = Field(..., min_length=3, max_length=64)
    training_day_type: TrainingDayType
    target_deficit_kcal: int = Field(
        default=0,
        ge=-600,
        le=750,
        description="Requested daily calorie deficit (positive) or surplus (negative).",
    )


class MacroTargetResult(BaseModel):
    """Structured macro targets adapted to the athlete's training load."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    athlete_id: str
    training_day_type: TrainingDayType
    target_calories: int = Field(..., ge=1200)
    protein_g: int
    carbs_g: int
    fat_g: int
    rationale: str


class RecipeSearchInput(BaseModel):
    """Validated input for searching quick high-protein recipes."""

    model_config = ConfigDict(extra="forbid")

    max_prep_minutes: int = Field(default=20, ge=3, le=60)
    min_protein_grams: int = Field(default=30, ge=10, le=80)
    meal_type: MealType | None = None
    excluded_allergens: list[Allergen] = Field(default_factory=list)
    query_keywords: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=5, ge=1, le=10)


class RecipeMatch(BaseModel):
    """Single matched high-protein recipe summary."""

    model_config = ConfigDict(extra="forbid")

    recipe_id: str
    name: str
    meal_type: MealType
    prep_minutes: int
    calories: int
    protein_g: int
    carbs_g: int
    fat_g: int
    allergens: list[str]
    estimated_cost_usd: float
    ingredients: list[dict[str, Any]]
    steps: list[str]
    relevance_score: float = Field(default=1.0, ge=0.0, le=1.0)


class RecipeSearchResult(BaseModel):
    """Structured recipe search output."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    total_matches: int
    recipes: list[RecipeMatch]


class AllergySwapInput(BaseModel):
    """Validated input for replacing an allergenic ingredient in a recipe."""

    model_config = ConfigDict(extra="forbid")

    recipe_id: str = Field(..., min_length=3, max_length=80)
    allergen_to_remove: Allergen


class AllergySwapResult(BaseModel):
    """Result of swapping out an allergenic ingredient."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    recipe_id: str
    recipe_name: str
    allergen_removed: Allergen
    swaps_applied: list[dict[str, str]]
    updated_ingredients: list[dict[str, Any]]
    adjusted_protein_g: int
    notes: str


class GroceryOrderInput(BaseModel):
    """Validated input for submitting a synthetic grocery cart order (HITL-gated)."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: str = Field(..., min_length=3, max_length=64)
    recipe_ids: list[str] = Field(..., min_length=1, max_length=14)
    servings_per_recipe: int = Field(default=2, ge=1, le=7)


class GroceryCartItem(BaseModel):
    """Itemized ingredient line in a grocery order."""

    model_config = ConfigDict(extra="forbid")

    ingredient: str
    quantity_note: str
    source_recipe_id: str


class GroceryOrderResult(BaseModel):
    """Outcome of a HITL-gated grocery order request."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["pending_confirmation", "confirmed", "rejected"]
    order_id: str | None = None
    athlete_id: str
    recipe_ids: list[str]
    servings_per_recipe: int
    estimated_total_usd: float
    items: list[GroceryCartItem]
    message: str


# ---------------------------------------------------------------------------
# Workout Schemas
# ---------------------------------------------------------------------------


class WorkoutSetLogInput(BaseModel):
    """Validated input for logging a completed resistance-training set."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: str = Field(..., min_length=3, max_length=64)
    exercise_id: str = Field(..., min_length=3, max_length=80)
    weight_kg: float = Field(..., ge=0.0, le=400.0)
    reps: int = Field(..., ge=1, le=50)
    rpe: float = Field(..., ge=5.0, le=10.0, description="Rate of Perceived Exertion (5.0-10.0).")


class WorkoutSetLogResult(BaseModel):
    """Result after recording a completed workout set."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    log_id: int
    athlete_id: str
    exercise_id: str
    exercise_name: str
    weight_kg: float
    reps: int
    rpe: float
    estimated_1rm_kg: float
    total_logged_sets_for_exercise: int


class OverloadRecommendationInput(BaseModel):
    """Validated input for computing progressive overload targets."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: str = Field(..., min_length=3, max_length=64)
    exercise_id: str = Field(..., min_length=3, max_length=80)


class OverloadRecommendationResult(BaseModel):
    """Readiness-aware progressive overload recommendation."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    athlete_id: str
    exercise_id: str
    exercise_name: str
    last_weight_kg: float | None
    last_reps: int | None
    last_rpe: float | None
    recommended_weight_kg: float | None
    recommended_rep_target: str
    load_change_pct: float
    readiness_adjustment: str
    rationale: str


class ExerciseSwapInput(BaseModel):
    """Validated input for finding injury-safe / equipment-matched exercise swaps."""

    model_config = ConfigDict(extra="forbid")

    current_exercise_id: str = Field(..., min_length=3, max_length=80)
    active_injuries: list[InjuryType] = Field(default_factory=list)
    available_equipment: list[EquipmentType] = Field(default_factory=list)


class ExerciseMatch(BaseModel):
    """Single safe exercise alternative."""

    model_config = ConfigDict(extra="forbid")

    exercise_id: str
    name: str
    movement_pattern: str
    primary_muscles: list[str]
    equipment: list[str]
    recommended_sets: int
    recommended_rep_range: str
    coaching_cue: str


class ExerciseSwapResult(BaseModel):
    """Result of swapping an exercise for injury or equipment constraints."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    replaced_exercise_id: str
    movement_pattern: str
    alternatives: list[ExerciseMatch]


class TrainingScheduleCommitInput(BaseModel):
    """Validated input for committing a weekly training block (HITL-gated)."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: str = Field(..., min_length=3, max_length=64)
    week_label: str = Field(..., min_length=3, max_length=40)
    session_days: list[str] = Field(..., min_length=1, max_length=7)
    exercise_ids: list[str] = Field(..., min_length=1, max_length=20)
    load_increase_pct: float = Field(default=2.5, ge=-20.0, le=25.0)


class TrainingScheduleCommitResult(BaseModel):
    """Outcome of a HITL-gated weekly training schedule commit."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["pending_confirmation", "confirmed", "rejected"]
    schedule_id: str | None = None
    athlete_id: str
    week_label: str
    session_days: list[str]
    exercise_ids: list[str]
    load_increase_pct: float
    safety_warnings: list[str] = Field(default_factory=list)
    message: str


# ---------------------------------------------------------------------------
# Self-Evaluation Critic Output Schema (used as ADK output_schema)
# ---------------------------------------------------------------------------


class PlanCriticVerdict(BaseModel):
    """Structured self-eval verdict produced by PlanCriticAgent in the sequential pipeline."""

    model_config = ConfigDict(extra="forbid")

    approved: bool = Field(
        ...,
        description="True only if all safety, protein, prep-time, allergen, and injury checks pass.",
    )
    protein_target_met: bool = Field(
        ..., description="Whether the meal plan hits the athlete's daily protein goal."
    )
    prep_time_respected: bool = Field(
        ..., description="Whether every suggested meal stays within max_meal_prep_minutes."
    )
    allergen_safe: bool = Field(
        ..., description="Whether zero restricted allergens appear in the meal plan."
    )
    injury_and_load_safe: bool = Field(
        ..., description="Whether exercises respect active injuries and safe overload limits."
    )
    calorie_floor_respected: bool = Field(
        ..., description="Whether total daily calories remain at or above 1200 kcal."
    )
    violations: list[str] = Field(
        default_factory=list,
        description="Specific policy or constraint violations discovered during self-evaluation.",
    )
    revised_summary: str = Field(
        ...,
        description="Concise athlete-ready final plan summary or exact corrective guidance.",
    )
