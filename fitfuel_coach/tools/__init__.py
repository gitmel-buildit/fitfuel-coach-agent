"""Domain tools for FitFuel Coach (profile, nutrition, and workout)."""

from fitfuel_coach.tools.nutrition_tools import (
    calculate_daily_macro_targets,
    search_quick_high_protein_recipes,
    submit_grocery_cart_order,
    swap_recipe_ingredient_for_allergy,
)
from fitfuel_coach.tools.profile_tools import (
    get_athlete_profile_and_readiness,
    update_athlete_constraints_and_goals,
)
from fitfuel_coach.tools.workout_tools import (
    commit_weekly_training_schedule,
    generate_progressive_overload_recommendation,
    log_completed_workout_set,
    swap_exercise_for_injury_or_equipment,
)

__all__ = [
    "calculate_daily_macro_targets",
    "commit_weekly_training_schedule",
    "generate_progressive_overload_recommendation",
    "get_athlete_profile_and_readiness",
    "log_completed_workout_set",
    "search_quick_high_protein_recipes",
    "submit_grocery_cart_order",
    "swap_exercise_for_injury_or_equipment",
    "swap_recipe_ingredient_for_allergy",
    "update_athlete_constraints_and_goals",
]
