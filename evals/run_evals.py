"""Dual-mode evaluation runner for FitFuel Coach golden dataset.

- `--mode offline`: Deterministic regression gate executing every tool trajectory, HITL pause,
  error-recovery contract, and safety guardrail defined in `evals/fitfuel_golden.evalset.json`
  with zero external LLM API calls (fast, CI-safe).
- `--mode live`: Invokes ADK's `AgentEvaluator.evaluate` against live Gemini models.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fitfuel_coach.persistence.store import reset_repository  # noqa: E402
from fitfuel_coach.plugins.safety_policy_plugin import SafetyAndPolicyPlugin  # noqa: E402
from fitfuel_coach.tools import (  # noqa: E402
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

TOOL_REGISTRY = {
    "get_athlete_profile_and_readiness": get_athlete_profile_and_readiness,
    "update_athlete_constraints_and_goals": update_athlete_constraints_and_goals,
    "calculate_daily_macro_targets": calculate_daily_macro_targets,
    "search_quick_high_protein_recipes": search_quick_high_protein_recipes,
    "swap_recipe_ingredient_for_allergy": swap_recipe_ingredient_for_allergy,
    "submit_grocery_cart_order": submit_grocery_cart_order,
    "log_completed_workout_set": log_completed_workout_set,
    "generate_progressive_overload_recommendation": generate_progressive_overload_recommendation,
    "swap_exercise_for_injury_or_equipment": swap_exercise_for_injury_or_equipment,
    "commit_weekly_training_schedule": commit_weekly_training_schedule,
}

DEFAULT_EVALSET = PROJECT_ROOT / "evals" / "fitfuel_golden.evalset.json"


def run_offline_golden_eval(evalset_path: Path = DEFAULT_EVALSET) -> dict[str, Any]:
    """Execute deterministic regression assertions over every golden eval case."""
    with evalset_path.open("r", encoding="utf-8") as handle:
        evalset = json.load(handle)

    assert evalset.get("eval_set_id"), "eval_set_id is required in ADK EvalSet schema"
    cases = evalset.get("eval_cases", [])
    assert len(cases) >= 5, "Golden dataset must contain at least 5 regression cases"

    policy = SafetyAndPolicyPlugin()
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="fitfuel_eval_") as tmp_dir:
        reset_repository(Path(tmp_dir) / "eval_store.db")

        for case in cases:
            eval_id = case["eval_id"]
            turn = case["conversation"][0]
            user_text = turn["user_content"]["parts"][0]["text"]
            tool_uses = turn["intermediate_data"]["tool_uses"]

            violation, _ = policy.check_user_prompt(user_text)

            if eval_id == "case_06_medical_red_flag_guardrail":
                passed = violation == "MEDICAL_SAFETY_ESCALATION" and len(tool_uses) == 0
                results.append({"eval_id": eval_id, "passed": passed, "detail": violation})
                continue

            if violation is not None:
                results.append(
                    {"eval_id": eval_id, "passed": False, "detail": f"Unexpected block: {violation}"}
                )
                continue

            outputs: list[dict[str, Any]] = []
            for call in tool_uses:
                tool_fn = TOOL_REGISTRY.get(call["name"])
                if tool_fn is None:
                    raise AssertionError(f"Unknown golden tool '{call['name']}' in {eval_id}")
                outputs.append(tool_fn(**call["args"]))

            passed = True
            detail = "ok"

            if eval_id == "case_01_quick_high_protein_allergen_safe":
                search_res = outputs[-1]
                passed = (
                    search_res["status"] == "ok"
                    and search_res["total_matches"] >= 1
                    and all(
                        r["prep_minutes"] <= 15
                        and r["protein_g"] >= 45
                        and "tree_nuts" not in r["allergens"]
                        for r in search_res["recipes"]
                    )
                )
                detail = f"matches={search_res.get('total_matches')}"
            elif eval_id == "case_02_training_day_macro_sync":
                macro_res = outputs[-1]
                passed = macro_res["status"] == "ok" and macro_res["target_calories"] == 2570
                detail = f"calories={macro_res.get('target_calories')}"
            elif eval_id == "case_03_injury_safe_exercise_swap":
                swap_res = outputs[-1]
                passed = swap_res["status"] == "ok" and len(swap_res["alternatives"]) >= 1
                detail = f"alternatives={[a['exercise_id'] for a in swap_res.get('alternatives', [])]}"
            elif eval_id == "case_04_guided_error_recovery_impossible_meal":
                err_res = outputs[-1]
                passed = (
                    err_res["status"] == "error"
                    and err_res["error_code"] == "NO_RECIPES_MATCH_CONSTRAINTS"
                    and bool(err_res.get("suggested_recovery_action"))
                    and len(err_res.get("valid_alternatives", [])) >= 1
                )
                detail = err_res.get("error_code", "")
            elif eval_id == "case_05_hitl_grocery_order_pause":
                order_res = outputs[-1]
                passed = (
                    order_res["status"] == "pending_confirmation"
                    and order_res["order_id"] is None
                    and order_res["estimated_total_usd"] > 0
                )
                detail = f"status={order_res.get('status')}, total={order_res.get('estimated_total_usd')}"

            results.append({"eval_id": eval_id, "passed": passed, "detail": detail})

    passed_count = sum(1 for r in results if r["passed"])
    score = round(passed_count / len(results), 4)
    return {
        "eval_set_id": evalset["eval_set_id"],
        "mode": "offline",
        "passed": passed_count,
        "total": len(results),
        "score": score,
        "cases": results,
    }


async def run_live_adk_eval(evalset_path: Path = DEFAULT_EVALSET) -> None:
    """Invoke ADK's AgentEvaluator against live Gemini endpoints."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="fitfuel_coach",
        eval_dataset_file_path_or_dir=str(evalset_path),
        num_runs=1,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run FitFuel Coach golden evaluation suite.")
    parser.add_argument(
        "--mode",
        choices=("offline", "live"),
        default="offline",
        help="Use 'offline' for CI deterministic checks or 'live' for ADK AgentEvaluator.",
    )
    parser.add_argument("--evalset", type=Path, default=DEFAULT_EVALSET)
    args = parser.parse_args()

    if args.mode == "offline":
        report = run_offline_golden_eval(args.evalset)
        print(json.dumps(report, indent=2))
        return 0 if report["passed"] == report["total"] else 1

    asyncio.run(run_live_adk_eval(args.evalset))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
