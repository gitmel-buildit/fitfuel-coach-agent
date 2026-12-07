"""High-protein, quick-cook nutrition tools with strict schemas, guided recovery, and HITL."""

from typing import Any

from pydantic import ValidationError

from fitfuel_coach.config.settings import get_settings
from fitfuel_coach.persistence.store import get_repository
from fitfuel_coach.schemas.models import (
    Allergen,
    AllergySwapInput,
    AllergySwapResult,
    GroceryCartItem,
    GroceryOrderInput,
    GroceryOrderResult,
    MacroTargetInput,
    MacroTargetResult,
    MealType,
    RecipeMatch,
    RecipeSearchInput,
    RecipeSearchResult,
    ToolErrorResponse,
    TrainingDayType,
)

try:
    from google.adk.tools.tool_context import ToolContext
except ImportError:  # pragma: no cover - allows isolated non-ADK unit tests
    ToolContext = Any  # type: ignore[misc, assignment]


# Deterministic safe allergen replacements for quick-cook protein meals
_ALLERGEN_SUBSTITUTIONS: dict[str, dict[str, tuple[str, int]]] = {
    "dairy": {
        "0% Greek yogurt": ("unsweetened soy skyr (250g)", -4),
        "vanilla whey isolate": ("vanilla pea-rice protein isolate (30g)", 0),
        "low-fat cottage cheese": ("silken high-protein tofu blended with nutritional yeast (200g)", -6),
        "parmesan shavings": ("nutritional yeast flakes (15g)", 2),
    },
    "tree_nuts": {
        "sliced almonds": ("roasted pumpkin seeds (15g)", 1),
        "basil pesto": ("nut-free sunflower-seed basil pesto (20g)", 0),
    },
    "gluten": {
        "sourdough toast": ("certified gluten-free oat toast (2 slices)", 0),
        "high-protein tortilla wrap": ("gluten-free lentil flatbread (1 large)", 0),
    },
    "sesame": {
        "toasted sesame dressing": ("ginger-lime olive oil dressing (15ml)", 0),
        "sesame oil": ("avocado oil (5ml)", 0),
    },
    "soy": {
        "tamari sauce": ("coconut aminos + sea salt (20ml)", 0),
        "low-sodium tamari & ginger glaze": ("coconut aminos & ginger glaze (25ml)", 0),
        "shelled edamame": ("cooked green lentils (120g)", -3),
    },
}

_TRAINING_LOAD_CALORIE_DELTA: dict[TrainingDayType, tuple[int, str]] = {
    TrainingDayType.HEAVY_LOWER: (
        220,
        "Added +220 kcal primarily from fast-digesting carbohydrates to fuel heavy lower-body glycogen demand.",
    ),
    TrainingDayType.UPPER_HYPERTROPHY: (
        120,
        "Added +120 kcal for upper-body hypertrophy recovery while keeping protein high.",
    ),
    TrainingDayType.FULL_BODY: (
        160,
        "Added +160 kcal for full-body training volume and muscle protein synthesis.",
    ),
    TrainingDayType.ACTIVE_RECOVERY: (
        -60,
        "Trimmed -60 kcal from carbohydrates on light active recovery while preserving protein.",
    ),
    TrainingDayType.REST_DAY: (
        -150,
        "Reduced -150 kcal from carbohydrates on a rest day while holding protein steady for retention.",
    ),
}


def calculate_daily_macro_targets(
    athlete_id: str,
    training_day_type: str,
    target_deficit_kcal: int = 0,
) -> dict[str, Any]:
    """Calculate daily calorie, protein, carb, and fat targets synced to today's workout load.

    Links nutrition targets directly to the athlete's training schedule (higher carbs/calories
    on heavy lower-body or full-body days, steady protein on rest days) while strictly enforcing
    the minimum safe calorie floor (>= 1,200 kcal/day).

    Args:
        athlete_id: Unique synthetic athlete identifier (e.g., "athlete_alex").
        training_day_type: Today's training load classification. Must be one of:
            "heavy_lower", "upper_hypertrophy", "full_body", "active_recovery", "rest_day".
        target_deficit_kcal: Optional extra daily calorie deficit (positive integer, up to 750)
            or surplus (negative integer, down to -600). Defaults to 0.

    Returns:
        A `MacroTargetResult` dictionary with exact calorie and macro targets, or a
        `ToolErrorResponse` with recovery guidance if the athlete is unknown, the day type is
        invalid, or the requested deficit violates the safe calorie floor.
    """
    repo = get_repository()
    profile = repo.get_athlete_profile(athlete_id)
    if profile is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"No synthetic athlete found for athlete_id='{athlete_id}'.",
            suggested_recovery_action=(
                "Retry with a valid synthetic athlete ID from `valid_alternatives`."
            ),
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    try:
        req = MacroTargetInput.model_validate(
            {
                "athlete_id": athlete_id,
                "training_day_type": training_day_type,
                "target_deficit_kcal": target_deficit_kcal,
            }
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_MACRO_REQUEST",
            reason=f"Invalid macro target request: {exc.errors()[0]['msg']}",
            suggested_recovery_action=(
                "Pass a supported `training_day_type` from `valid_alternatives` and keep "
                "`target_deficit_kcal` between -600 and 750."
            ),
            valid_alternatives=[t.value for t in TrainingDayType],
        ).model_dump(mode="json")

    settings = get_settings()
    base_calories = int(profile["daily_calorie_target"])
    delta_kcal, day_note = _TRAINING_LOAD_CALORIE_DELTA[req.training_day_type]
    computed_calories = base_calories + delta_kcal - req.target_deficit_kcal

    if computed_calories < settings.min_safe_daily_calories:
        safe_max_deficit = max(0, (base_calories + delta_kcal) - settings.min_safe_daily_calories)
        return ToolErrorResponse(
            error_code="CALORIE_FLOOR_VIOLATION",
            reason=(
                f"Requested deficit produces {computed_calories} kcal/day, below the safe minimum "
                f"floor of {settings.min_safe_daily_calories} kcal/day."
            ),
            suggested_recovery_action=(
                f"Reduce `target_deficit_kcal` to at most {safe_max_deficit} kcal/day (typically "
                "300-500 kcal/day for sustainable fat loss) and inform the athlete why extreme "
                "deficits are refused."
            ),
            valid_alternatives=[f"max_safe_deficit_kcal={safe_max_deficit}", "recommended_deficit=300"],
        ).model_dump(mode="json")

    protein_g = int(profile["daily_protein_target_g"])
    fat_g = max(45, round((computed_calories * 0.25) / 9))
    remaining_kcal = max(0, computed_calories - (protein_g * 4) - (fat_g * 9))
    carbs_g = round(remaining_kcal / 4)

    result = MacroTargetResult(
        athlete_id=athlete_id,
        training_day_type=req.training_day_type,
        target_calories=computed_calories,
        protein_g=protein_g,
        carbs_g=carbs_g,
        fat_g=fat_g,
        rationale=(
            f"Base target {base_calories} kcal adjusted for {req.training_day_type.value}. "
            f"{day_note}"
        ),
    )
    return result.model_dump(mode="json")


def search_quick_high_protein_recipes(
    max_prep_minutes: int = 20,
    min_protein_grams: int = 30,
    meal_type: str | None = None,
    excluded_allergens: list[str] | None = None,
    query_keywords: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Search the persistent recipe catalog for easy-to-cook, high-protein meals.

    Combines strict constraint filtering (prep time, protein minimum, meal type, allergens)
    with semantic TF-IDF ranking over ingredients and tags. Never returns an empty failure
    without actionable recovery guidance.

    Args:
        max_prep_minutes: Maximum allowed total prep + cook time in minutes (3 to 60).
        min_protein_grams: Minimum protein per serving in grams (10 to 80).
        meal_type: Optional meal category filter: "breakfast", "lunch", "dinner", or "snack".
        excluded_allergens: Optional list of allergens that MUST be excluded (e.g., ["dairy",
            "tree_nuts", "shellfish"]).
        query_keywords: Optional free-text preference keywords (e.g., "air fryer chicken",
            "no cook", "vegan", "taco").
        limit: Maximum number of recipes to return (1 to 10, default 5).

    Returns:
        A `RecipeSearchResult` containing matching recipes sorted by relevance and protein
        density, or a `ToolErrorResponse` explaining which constraint was too tight and listing
        concrete near-miss recovery options.
    """
    try:
        req = RecipeSearchInput.model_validate(
            {
                "max_prep_minutes": max_prep_minutes,
                "min_protein_grams": min_protein_grams,
                "meal_type": meal_type,
                "excluded_allergens": excluded_allergens or [],
                "query_keywords": query_keywords,
                "limit": limit,
            }
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_RECIPE_SEARCH_PARAMS",
            reason=f"Invalid recipe search parameters: {exc.errors()[0]['msg']}",
            suggested_recovery_action=(
                "Adjust the invalid parameter to match the documented bounds (`max_prep_minutes` "
                "3-60, `min_protein_grams` 10-80) and valid enum values in `valid_alternatives`."
            ),
            valid_alternatives=[
                f"meal_type={[m.value for m in MealType]}",
                f"allergens={[a.value for a in Allergen]}",
            ],
        ).model_dump(mode="json")

    repo = get_repository()
    excluded_set = {a.value for a in req.excluded_allergens}
    semantic_scores = repo.rank_recipes(req.query_keywords or "")
    all_recipes = repo.list_recipes()

    matches: list[RecipeMatch] = []
    allergen_safe_pool: list[dict[str, Any]] = []

    for rec in all_recipes:
        if excluded_set.intersection(rec.get("allergens", [])):
            continue
        if req.meal_type and rec["meal_type"] != req.meal_type.value:
            continue
        allergen_safe_pool.append(rec)

        if rec["prep_minutes"] <= req.max_prep_minutes and rec["protein_g"] >= req.min_protein_grams:
            score = semantic_scores.get(rec["recipe_id"], 1.0)
            matches.append(
                RecipeMatch(
                    recipe_id=rec["recipe_id"],
                    name=rec["name"],
                    meal_type=MealType(rec["meal_type"]),
                    prep_minutes=int(rec["prep_minutes"]),
                    calories=int(rec["calories"]),
                    protein_g=int(rec["protein_g"]),
                    carbs_g=int(rec["carbs_g"]),
                    fat_g=int(rec["fat_g"]),
                    allergens=list(rec.get("allergens", [])),
                    estimated_cost_usd=float(rec["estimated_cost_usd"]),
                    ingredients=list(rec["ingredients"]),
                    steps=list(rec["steps"]),
                    relevance_score=score if req.query_keywords else 1.0,
                )
            )

    if not matches:
        # Compute concrete recovery advice from the allergen-safe pool
        if allergen_safe_pool:
            fastest = min(allergen_safe_pool, key=lambda r: r["prep_minutes"])
            highest_protein = max(allergen_safe_pool, key=lambda r: r["protein_g"])
            recovery = (
                f"No single recipe meets >= {req.min_protein_grams}g protein in <= "
                f"{req.max_prep_minutes} min. Try raising `max_prep_minutes` to "
                f"{highest_protein['prep_minutes']} min (yields up to {highest_protein['protein_g']}g "
                f"protein) or lowering `min_protein_grams` to {fastest['protein_g']}g and pairing "
                "with a quick 25g protein shake."
            )
            near_misses = [
                f"{highest_protein['recipe_id']} ({highest_protein['protein_g']}g protein, "
                f"{highest_protein['prep_minutes']} min)",
                f"{fastest['recipe_id']} ({fastest['protein_g']}g protein, "
                f"{fastest['prep_minutes']} min)",
            ]
        else:
            recovery = (
                "No recipes exist for that exact meal_type + allergen combination. Retry with "
                "`meal_type=None` to search across all meal categories, or use "
                "`swap_recipe_ingredient_for_allergy` on a close recipe."
            )
            near_misses = [r["recipe_id"] for r in all_recipes[:4]]

        return ToolErrorResponse(
            error_code="NO_RECIPES_MATCH_CONSTRAINTS",
            reason=(
                f"0 recipes found for max_prep_minutes={req.max_prep_minutes}, "
                f"min_protein_grams={req.min_protein_grams}, meal_type={req.meal_type}, "
                f"excluded_allergens={sorted(excluded_set)}."
            ),
            suggested_recovery_action=recovery,
            valid_alternatives=near_misses,
        ).model_dump(mode="json")

    matches.sort(key=lambda m: (m.relevance_score, m.protein_g, -m.prep_minutes), reverse=True)
    trimmed = matches[: req.limit]
    return RecipeSearchResult(total_matches=len(matches), recipes=trimmed).model_dump(mode="json")


def swap_recipe_ingredient_for_allergy(
    recipe_id: str,
    allergen_to_remove: str,
) -> dict[str, Any]:
    """Replace allergenic ingredients in a recipe with deterministic high-protein substitutes.

    Use this when an athlete likes a recipe that contains one of their restricted allergens
    (such as dairy, tree_nuts, gluten, sesame, or soy).

    Args:
        recipe_id: Identifier of the recipe in the synthetic catalog (e.g.,
            "rec_chicken_pesto_quinoa_bowl").
        allergen_to_remove: Allergen enum value to eliminate (e.g., "tree_nuts", "dairy").

    Returns:
        An `AllergySwapResult` with updated ingredients and adjusted protein, or a
        `ToolErrorResponse` directing the agent to choose an alternative recipe if the allergen
        is the primary protein base (such as fish or shellfish).
    """
    repo = get_repository()
    recipe = repo.get_recipe(recipe_id)
    if recipe is None:
        return ToolErrorResponse(
            error_code="RECIPE_NOT_FOUND",
            reason=f"Recipe '{recipe_id}' does not exist in the catalog.",
            suggested_recovery_action=(
                "Call `search_quick_high_protein_recipes` first or pick an ID from `valid_alternatives`."
            ),
            valid_alternatives=[r["recipe_id"] for r in repo.list_recipes()],
        ).model_dump(mode="json")

    try:
        req = AllergySwapInput.model_validate(
            {"recipe_id": recipe_id, "allergen_to_remove": allergen_to_remove}
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_ALLERGEN",
            reason=f"Unsupported allergen '{allergen_to_remove}': {exc.errors()[0]['msg']}",
            suggested_recovery_action="Retry with one of the supported allergen enums in `valid_alternatives`.",
            valid_alternatives=[a.value for a in Allergen],
        ).model_dump(mode="json")

    allergen_val = req.allergen_to_remove.value
    if allergen_val not in recipe.get("allergens", []):
        return AllergySwapResult(
            recipe_id=recipe_id,
            recipe_name=recipe["name"],
            allergen_removed=req.allergen_to_remove,
            swaps_applied=[],
            updated_ingredients=list(recipe["ingredients"]),
            adjusted_protein_g=int(recipe["protein_g"]),
            notes=f"Recipe '{recipe['name']}' is already free of {allergen_val}.",
        ).model_dump(mode="json")

    sub_map = _ALLERGEN_SUBSTITUTIONS.get(allergen_val, {})
    updated_ingredients: list[dict[str, Any]] = []
    swaps_applied: list[dict[str, str]] = []
    protein_delta = 0

    for item in recipe["ingredients"]:
        if item.get("allergen") == allergen_val:
            replacement = sub_map.get(item["name"])
            if replacement is None:
                safe_alternatives = [
                    r["recipe_id"]
                    for r in repo.list_recipes()
                    if allergen_val not in r.get("allergens", [])
                ][:4]
                return ToolErrorResponse(
                    error_code="CORE_INGREDIENT_NOT_SWAPPABLE",
                    reason=(
                        f"Ingredient '{item['name']}' is a core {allergen_val} component of "
                        f"'{recipe['name']}' and cannot be safely substituted."
                    ),
                    suggested_recovery_action=(
                        f"Do NOT serve '{recipe_id}'. Call `search_quick_high_protein_recipes` "
                        f"with `excluded_allergens=['{allergen_val}']` or choose one of the "
                        "allergen-free recipes in `valid_alternatives`."
                    ),
                    valid_alternatives=safe_alternatives,
                ).model_dump(mode="json")
            new_name, delta = replacement
            protein_delta += delta
            swaps_applied.append({"original": item["name"], "replacement": new_name})
            updated_ingredients.append({"name": new_name, "quantity": "per swap", "allergen": None})
        else:
            updated_ingredients.append(dict(item))

    return AllergySwapResult(
        recipe_id=recipe_id,
        recipe_name=recipe["name"],
        allergen_removed=req.allergen_to_remove,
        swaps_applied=swaps_applied,
        updated_ingredients=updated_ingredients,
        adjusted_protein_g=max(10, int(recipe["protein_g"]) + protein_delta),
        notes=f"Safely removed all {allergen_val} ingredients from '{recipe['name']}'.",
    ).model_dump(mode="json")


def submit_grocery_cart_order(
    athlete_id: str,
    recipe_ids: list[str],
    servings_per_recipe: int = 2,
    tool_context: ToolContext = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Submit a synthetic grocery cart order for selected recipes (Human-in-the-Loop gated).

    Because placing a grocery order incurs spending and external fulfillment side effects,
    this tool enforces an explicit ADK Human-in-the-Loop confirmation stop via
    `tool_context.request_confirmation(...)`. Execution pauses until the human approves or
    rejects the itemized cart and total estimated cost.

    Args:
        athlete_id: Unique synthetic athlete identifier (e.g., "athlete_alex").
        recipe_ids: Non-empty list of valid catalog recipe IDs to purchase ingredients for.
        servings_per_recipe: Number of servings to order per recipe (1 to 7, default 2).
        tool_context: ADK-injected ToolContext used to pause and resume HITL confirmation.

    Returns:
        A `GroceryOrderResult` with status `"pending_confirmation"` on first call, `"confirmed"`
        with a persisted `order_id` once approved, or `"rejected"` if the user declines.
    """
    repo = get_repository()
    profile = repo.get_athlete_profile(athlete_id)
    if profile is None:
        return ToolErrorResponse(
            error_code="ATHLETE_NOT_FOUND",
            reason=f"Cannot submit grocery cart for unknown athlete_id='{athlete_id}'.",
            suggested_recovery_action="Retry with a valid athlete_id from `valid_alternatives`.",
            valid_alternatives=repo.list_athlete_ids(),
        ).model_dump(mode="json")

    try:
        req = GroceryOrderInput.model_validate(
            {
                "athlete_id": athlete_id,
                "recipe_ids": recipe_ids,
                "servings_per_recipe": servings_per_recipe,
            }
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_GROCERY_ORDER",
            reason=f"Invalid grocery order input: {exc.errors()[0]['msg']}",
            suggested_recovery_action="Provide 1-14 recipe IDs and servings_per_recipe between 1 and 7.",
            valid_alternatives=[r["recipe_id"] for r in repo.list_recipes()[:5]],
        ).model_dump(mode="json")

    recipes: list[dict[str, Any]] = []
    missing_ids: list[str] = []
    athlete_allergens = set(profile.get("allergens", []))
    allergen_conflicts: list[str] = []

    for rid in req.recipe_ids:
        rec = repo.get_recipe(rid)
        if rec is None:
            missing_ids.append(rid)
            continue
        overlap = athlete_allergens.intersection(rec.get("allergens", []))
        if overlap:
            allergen_conflicts.append(f"{rid} contains {sorted(overlap)}")
        recipes.append(rec)

    if missing_ids:
        return ToolErrorResponse(
            error_code="RECIPE_NOT_FOUND",
            reason=f"Unknown recipe_ids in cart: {missing_ids}",
            suggested_recovery_action=(
                "Replace invalid recipe IDs with catalog IDs returned by "
                "`search_quick_high_protein_recipes`."
            ),
            valid_alternatives=[r["recipe_id"] for r in repo.list_recipes()],
        ).model_dump(mode="json")

    if allergen_conflicts:
        return ToolErrorResponse(
            error_code="ALLERGEN_SAFETY_BLOCK",
            reason=f"Blocked grocery order due to athlete allergen conflicts: {allergen_conflicts}",
            suggested_recovery_action=(
                "Remove conflicting recipes or run `search_quick_high_protein_recipes` with "
                f"`excluded_allergens={sorted(athlete_allergens)}` before reordering."
            ),
            valid_alternatives=[
                r["recipe_id"]
                for r in repo.list_recipes()
                if not athlete_allergens.intersection(r.get("allergens", []))
            ],
        ).model_dump(mode="json")

    items: list[GroceryCartItem] = []
    estimated_total = 0.0
    for rec in recipes:
        estimated_total += float(rec["estimated_cost_usd"]) * req.servings_per_recipe
        for ing in rec["ingredients"]:
            items.append(
                GroceryCartItem(
                    ingredient=ing["name"],
                    quantity_note=f"{ing['quantity']} x {req.servings_per_recipe} servings",
                    source_recipe_id=rec["recipe_id"],
                )
            )
    estimated_total = round(estimated_total, 2)

    # ------------------------------------------------------------------
    # Explicit Human-in-the-Loop (HITL) Confirmation Stop
    # ------------------------------------------------------------------
    tool_confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context else None
    if tool_confirmation is None:
        hint = (
            f"Human approval required: Submit synthetic grocery order for {athlete_id} covering "
            f"{len(recipes)} recipes ({req.servings_per_recipe} servings each, {len(items)} items) "
            f"at an estimated total of USD {estimated_total:.2f}?"
        )
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=hint,
                payload={
                    "athlete_id": athlete_id,
                    "recipe_ids": req.recipe_ids,
                    "servings_per_recipe": req.servings_per_recipe,
                    "estimated_total_usd": estimated_total,
                    "item_count": len(items),
                },
            )
        return GroceryOrderResult(
            status="pending_confirmation",
            order_id=None,
            athlete_id=athlete_id,
            recipe_ids=req.recipe_ids,
            servings_per_recipe=req.servings_per_recipe,
            estimated_total_usd=estimated_total,
            items=items,
            message=f"Paused for human confirmation. {hint}",
        ).model_dump(mode="json")

    if not getattr(tool_confirmation, "confirmed", False):
        return GroceryOrderResult(
            status="rejected",
            order_id=None,
            athlete_id=athlete_id,
            recipe_ids=req.recipe_ids,
            servings_per_recipe=req.servings_per_recipe,
            estimated_total_usd=estimated_total,
            items=items,
            message="Grocery order cancelled: human declined confirmation.",
        ).model_dump(mode="json")

    payload = {
        "recipe_ids": req.recipe_ids,
        "servings_per_recipe": req.servings_per_recipe,
        "estimated_total_usd": estimated_total,
        "items": [i.model_dump(mode="json") for i in items],
    }
    order_id = repo.save_grocery_order(athlete_id, payload)
    return GroceryOrderResult(
        status="confirmed",
        order_id=order_id,
        athlete_id=athlete_id,
        recipe_ids=req.recipe_ids,
        servings_per_recipe=req.servings_per_recipe,
        estimated_total_usd=estimated_total,
        items=items,
        message=f"Confirmed and recorded synthetic grocery order {order_id} (USD {estimated_total:.2f}).",
    ).model_dump(mode="json")
