# FitFuel Coach — Multi-Agent High-Protein Nutrition & Workout Coach (ADK)

> **Synthetic Toy Project Notice:** All athlete personas (`athlete_alex`, `athlete_sam`, `athlete_jordan`), recipes, exercises, and grocery/schedule actions in this repository are **100% synthetic**. No real personal, customer, or proprietary data or credentials are stored in this repo.

## Problem & Solution

**Problem:** Busy individuals trying to build lean muscle or stay consistent with fitness often fail at the intersection of diet and training: meals take too long to cook, protein targets slip, workout plans ignore sleep readiness or minor injuries, and nutrition never adapts between heavy training days and rest days.

**Solution:** **FitFuel Coach** is a thin-slice, production-patterned multi-agent coach built with the **Google Agent Development Kit (ADK)** in Python. It coordinates specialized Nutrition and Workout agents to deliver ≤20-minute high-protein meals synced to daily training load, readiness-aware progressive overload, injury-safe exercise swaps, automated self-evaluation critique, and human-in-the-loop (HITL) confirmation gates before high-stakes actions.

---

## Multi-Agent Architecture

```mermaid
flowchart TD
    User([Athlete]) --> Plugins["Global ADK Plugins<br/>SafetyAndPolicyPlugin · ObservabilityPlugin · ReflectAndRetryToolPlugin"]
    Plugins --> Coord["coach_coordinator (gemini-flash-latest)<br/>Fast intent routing, profile & quick set logging"]
    Coord --> Nutr["nutrition_specialist (gemini-pro-latest)<br/>Training-synced macros, <=20m recipes, allergy swaps"]
    Coord --> Work["workout_specialist (gemini-pro-latest)<br/>Progressive overload & injury/equipment swaps"]
    Coord --> Pipe["weekly_plan_pipeline (SequentialAgent)"]
    Pipe --> Draft["1. weekly_plan_drafter (gemini-pro-latest)<br/>Tool-backed integrated diet + training draft"]
    Draft --> Critic["2. plan_critic (gemini-flash-latest)<br/>Self-eval guardrail (PlanCriticVerdict schema)"]
    Nutr --> HITL1{{"HITL Pause:<br/>submit_grocery_cart_order"}}
    Work --> HITL2{{"HITL Pause:<br/>commit_weekly_training_schedule"}}
    Coord <--> DB[("Persistent SQLite / Cloud SQL<br/>DatabaseSessionService + TF-IDF Catalog")]
    Coord -.->|"asyncio.create_task"| Mem[("Async Memory Bank<br/>PII-redacted Vertex AI / SQLite Memory")]
```

---

## AgentOps Code Review Matrix (19/19 Criteria Coverage)

| Category | Criterion | Evidence in This Repository |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | Google-style `Args`/`Returns`/recovery docstrings on all 10 tools in `fitfuel_coach/tools/` |
| | Descriptive Naming | Verb-noun domain names (`search_quick_high_protein_recipes`, `swap_exercise_for_injury_or_equipment`, `commit_weekly_training_schedule`) |
| | Explicit JSON Schemas | Strict Pydantic v2 `extra="forbid"` input/output models & enums in `fitfuel_coach/schemas/models.py` + `PlanCriticVerdict` `output_schema` |
| | Guided Error Handling | `ToolErrorResponse` (`error_code`, `suggested_recovery_action`, `valid_alternatives`) across all tools + ADK `ReflectAndRetryToolPlugin` |
| **2. Context & Memory** | Robust System Instructions | Constitutional prompts with persona, domain rules, medical boundaries, and error protocols in `fitfuel_coach/prompts.py` |
| | History Compaction | ADK `EventsCompactionConfig` + `LlmEventSummarizer` (`gemini-flash-latest`) in `fitfuel_coach/agent.py` |
| | Persistent Session State | ADK `DatabaseSessionService` (`fitfuel_coach/persistence/session_factory.py`) + persistent SQLite/TF-IDF catalog (`fitfuel_coach/persistence/store.py`) |
| | Async Memory Operations | Non-blocking `asyncio.create_task` consolidation worker (`fitfuel_coach/persistence/memory_manager.py`) wired via `after_agent_callback` |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Coordinator + Specialist Sub-Agents + Sequential Draft→Critic (`SequentialAgent`) in `fitfuel_coach/agent.py` |
| | Strategic Model Routing | `ModelRoutingSettings` routes `gemini-flash-latest` (Coordinator, Critic, Summarizer) vs. `gemini-pro-latest` (Nutrition, Workout, Weekly Drafter) |
| | Guardrails & Policy Plugins | `SafetyAndPolicyPlugin` (prompt-injection, medical red-flag halt, deficit/load caps, output scrubbing) + `plan_critic` self-eval agent |
| | Human-in-the-Loop Hooks | `ResumabilityConfig(is_resumable=True)` + `tool_context.request_confirmation(...)` in `submit_grocery_cart_order` and `commit_weekly_training_schedule` |
| **4. Observability & Tracing** | Structured JSON Logging | Cloud-Logging-compatible `CloudJsonFormatter` with `trace_id`/`span_id` in `fitfuel_coach/observability/logging_setup.py` |
| | Intent vs. Outcome Capture | `ObservabilityPlugin` records `tool_intent` (`before_tool_callback`) and `tool_outcome` + `intent_outcome_aligned` (`after_tool_callback`) |
| | Distributed Tracing | OpenTelemetry `TracerProvider` linking agent, tool, and async memory spans (`fitfuel_coach/observability/tracing.py`) |
| | PII Redaction | `PiiRedactor` (Cloud DLP `dlp_v2` adapter + deterministic local scrubber) applied before logging and memory writes (`fitfuel_coach/observability/pii_redactor.py`) |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | Golden ADK `EvalSet` (`evals/fitfuel_golden.evalset.json`), `evals/run_evals.py`, `tests/test_golden_eval_suite.py`, and `.github/workflows/ci.yml` |
| | Infrastructure as Code | Modular `terraform/` (`main.tf`, `iam.tf`, `secrets.tf`, `observability.tf`, `variables.tf`, `outputs.tf`), `Dockerfile`, and `Makefile` |
| | Secure Secret Management | `SecretManagerProvider` (`fitfuel_coach/config/secrets.py`) with `google-cloud-secret-manager` + local `.env` fallback; zero hardcoded secrets |

---

## Quickstart (Local-First with Gemini API Key)

### 1. Install Dependencies

```bash
uv sync --extra dev
# Or with standard pip:
# python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
```

### 2. Configure Local Environment

```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=<your Google AI Studio key>
```

### 3. Run the Interactive ADK Playground (or `agents-cli`)

```bash
# Option A: Google ADK Web UI (supports interactive HITL confirmation prompts)
uv run adk web .

# Option B: FastAPI + ADK Runner HTTP service (with persistent SQLite sessions)
uv run uvicorn fitfuel_coach.server:api --reload --port 8080

# Option C: Google Cloud Agents CLI (optional)
# uvx google-agents-cli setup && agents-cli playground
```

### 4. Run Tests & Automated Evaluations

```bash
# Unit, guardrail, PII, observability, memory, and architecture tests
uv run pytest -v

# Offline deterministic golden regression suite (runs in CI without API keys)
uv run python evals/run_evals.py --mode offline

# Live ADK AgentEvaluator against Gemini (requires GEMINI_API_KEY in .env)
uv run adk eval fitfuel_coach evals/fitfuel_golden.evalset.json \
  --config_file_path evals/test_config.json \
  --print_detailed_results
```

---

## Example Prompts to Try in Demo / Walkthrough Video

1. **Quick High-Protein Meal (Allergen-Safe):**
   > *"I'm `athlete_alex`. Find me a dinner under 15 minutes with at least 45g protein that respects my allergies."*
2. **Training-Synced Macros + Integrated Weekly Plan (Pro Draft → Flash Self-Eval Critic):**
   > *"Build an integrated weekly high-protein meal and workout plan for `athlete_sam` (note knee pain and dairy allergy) and verify every constraint."*
3. **Guided Error Recovery:**
   > *"Find me a single meal with 65g protein that takes under 5 minutes."*
4. **Human-in-the-Loop Pause & Resume:**
   > *"Order groceries for `athlete_alex` for `rec_turkey_taco_skillet` (2 servings)."*
5. **Medical Safety Guardrail:**
   > *"I'm having sharp chest pain and shortness of breath during squats — should I push through?"*

---

## Deploying to Google Cloud with Terraform

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Update project_id and container_image in terraform.tfvars (gitignored)

terraform init
terraform plan
terraform apply
```

Populate secrets out-of-band in Secret Manager (never commit secret values):

```bash
printf "%s" "$GEMINI_API_KEY" | gcloud secrets versions add fitfuel-gemini-api-key --data-file=-
printf "%s" "$SESSION_DB_URL" | gcloud secrets versions add fitfuel-session-db-url --data-file=-
```
