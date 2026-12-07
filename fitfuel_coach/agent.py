"""Multi-agent ADK application assembly for FitFuel Coach.

Implements:
- Proven multi-agent orchestration: Coordinator + Specialist Sub-Agents + Sequential
  Draft-and-Critique Pipeline (`CoachCoordinator` -> `NutritionSpecialist`,
  `WorkoutSpecialist`, `WeeklyPlanPipeline [WeeklyPlanDrafter -> PlanCritic]`).
- Strategic model routing: `gemini-flash-latest` for coordination, compaction summarization,
  and self-eval critique; `gemini-pro-latest` for multi-constraint meal and training planning.
- Context bloat management: ADK `EventsCompactionConfig` with `LlmEventSummarizer`.
- Human-in-the-Loop resumability: `ResumabilityConfig(is_resumable=True)`.
- Global lifecycle plugins: `SafetyAndPolicyPlugin`, `ObservabilityPlugin`, and ADK's
  `ReflectAndRetryToolPlugin`.
"""

from __future__ import annotations

import inspect
from typing import Any

from dotenv import load_dotenv

from fitfuel_coach.config.secrets import get_secret_provider
from fitfuel_coach.config.settings import FitFuelSettings, get_settings
from fitfuel_coach.observability.logging_setup import configure_structured_logging
from fitfuel_coach.observability.tracing import configure_tracing
from fitfuel_coach.persistence.memory_manager import schedule_async_memory_consolidation
from fitfuel_coach.plugins.observability_plugin import ObservabilityPlugin
from fitfuel_coach.plugins.safety_policy_plugin import SafetyAndPolicyPlugin
from fitfuel_coach.prompts import (
    COORDINATOR_CONSTITUTION,
    NUTRITION_SPECIALIST_CONSTITUTION,
    PLAN_CRITIC_CONSTITUTION,
    WEEKLY_PLAN_DRAFTER_CONSTITUTION,
    WORKOUT_SPECIALIST_CONSTITUTION,
)
from fitfuel_coach.schemas.models import PlanCriticVerdict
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

load_dotenv()


def _build_compaction_config(settings: FitFuelSettings) -> Any:
    """Build ADK EventsCompactionConfig compatible across google-adk 1.x releases."""
    from google.adk.apps.app import EventsCompactionConfig
    from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
    from google.adk.models import Gemini

    summarizer = LlmEventSummarizer(llm=Gemini(model=settings.models.fast_model))
    kwargs: dict[str, Any] = {
        "compaction_interval": settings.compaction.compaction_interval,
        "overlap_size": settings.compaction.overlap_size,
        "summarizer": summarizer,
    }
    accepted = inspect.signature(EventsCompactionConfig).parameters
    if "token_threshold" in accepted:
        kwargs["token_threshold"] = settings.compaction.token_threshold
    if "event_retention_size" in accepted:
        kwargs["event_retention_size"] = settings.compaction.event_retention_size
    return EventsCompactionConfig(**kwargs)


def build_agents(settings: FitFuelSettings | None = None) -> dict[str, Any]:
    """Construct the multi-agent hierarchy with explicit Flash vs. Pro model routing."""
    from google.adk.agents import LlmAgent, SequentialAgent

    cfg = settings or get_settings()

    # Specialist 1: Nutrition (Pro tier for multi-constraint macro + recipe optimization)
    nutrition_specialist = LlmAgent(
        name="nutrition_specialist",
        model=cfg.models.planning_model,
        description=(
            "High-protein, quick-cook nutrition specialist. Handles training-synced macro "
            "targets, <=20-minute recipe searches, allergen swaps, and HITL-gated grocery orders."
        ),
        instruction=NUTRITION_SPECIALIST_CONSTITUTION,
        tools=[
            get_athlete_profile_and_readiness,
            calculate_daily_macro_targets,
            search_quick_high_protein_recipes,
            swap_recipe_ingredient_for_allergy,
            submit_grocery_cart_order,
        ],
    )

    # Specialist 2: Workout (Pro tier for progressive overload & injury-safe programming)
    workout_specialist = LlmAgent(
        name="workout_specialist",
        model=cfg.models.planning_model,
        description=(
            "Strength and workout specialist. Handles set logging, readiness-aware progressive "
            "overload targets, injury/equipment exercise swaps, and HITL-gated schedule commits."
        ),
        instruction=WORKOUT_SPECIALIST_CONSTITUTION,
        tools=[
            get_athlete_profile_and_readiness,
            log_completed_workout_set,
            generate_progressive_overload_recommendation,
            swap_exercise_for_injury_or_equipment,
            commit_weekly_training_schedule,
        ],
    )

    # Sequential Pattern: Draft (Pro) -> Self-Eval Critic (Flash with strict Pydantic output_schema)
    weekly_plan_drafter = LlmAgent(
        name="weekly_plan_drafter",
        model=cfg.models.planning_model,
        description="Drafts an integrated weekly high-protein meal and workout plan using verified tools.",
        instruction=WEEKLY_PLAN_DRAFTER_CONSTITUTION,
        tools=[
            get_athlete_profile_and_readiness,
            calculate_daily_macro_targets,
            search_quick_high_protein_recipes,
            generate_progressive_overload_recommendation,
            swap_exercise_for_injury_or_equipment,
        ],
        output_key="draft_weekly_plan",
    )

    plan_critic = LlmAgent(
        name="plan_critic",
        model=cfg.models.fast_model,
        description=(
            "Self-evaluation guardrail verifying drafted plans against protein, prep-time, "
            "allergen, injury, and calorie-floor constraints."
        ),
        instruction=PLAN_CRITIC_CONSTITUTION,
        output_schema=PlanCriticVerdict,
        output_key="plan_critic_verdict",
    )

    weekly_plan_pipeline = SequentialAgent(
        name="weekly_plan_pipeline",
        description=(
            "Sequential draft-and-critique pipeline for full integrated weekly nutrition + "
            "workout plans verified by an automated self-evaluation critic."
        ),
        sub_agents=[weekly_plan_drafter, plan_critic],
    )

    # Root Coordinator (Flash tier for low-latency routing, quick logging, and synthesis)
    coach_coordinator = LlmAgent(
        name="coach_coordinator",
        model=cfg.models.fast_model,
        description=(
            "Primary FitFuel Coach coordinator routing between nutrition, workout, and integrated "
            "weekly planning specialists while handling quick profile/set updates."
        ),
        instruction=COORDINATOR_CONSTITUTION,
        tools=[
            get_athlete_profile_and_readiness,
            update_athlete_constraints_and_goals,
            log_completed_workout_set,
        ],
        sub_agents=[
            nutrition_specialist,
            workout_specialist,
            weekly_plan_pipeline,
        ],
        after_agent_callback=schedule_async_memory_consolidation,
    )

    return {
        "root_agent": coach_coordinator,
        "nutrition_specialist": nutrition_specialist,
        "workout_specialist": workout_specialist,
        "weekly_plan_drafter": weekly_plan_drafter,
        "plan_critic": plan_critic,
        "weekly_plan_pipeline": weekly_plan_pipeline,
    }


def build_app(settings: FitFuelSettings | None = None) -> tuple[Any, dict[str, Any]]:
    """Assemble the complete ADK App with compaction, resumability, and global plugins."""
    from google.adk.apps import App, ResumabilityConfig
    from google.adk.plugins import ReflectAndRetryToolPlugin

    cfg = settings or get_settings()
    configure_structured_logging(cfg)
    configure_tracing(cfg)
    get_secret_provider().bootstrap_runtime_env()

    agents = build_agents(cfg)
    compaction_cfg = _build_compaction_config(cfg)

    adk_app = App(
        name=cfg.app_name,
        root_agent=agents["root_agent"],
        events_compaction_config=compaction_cfg,
        resumability_config=ResumabilityConfig(is_resumable=True),
        plugins=[
            SafetyAndPolicyPlugin(),
            ObservabilityPlugin(),
            ReflectAndRetryToolPlugin(max_retries=2),
        ],
    )
    return adk_app, agents


# Standard ADK module-level symbols discovered by `adk web`, `adk run`, `adk eval`, and `agents-cli`
app, _AGENTS = build_app()
root_agent = _AGENTS["root_agent"]
