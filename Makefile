.PHONY: install playground serve test eval-offline eval-live lint tf-validate

install:
	uv sync --extra dev --extra gcp

playground:
	uv run adk web .

serve:
	uv run uvicorn fitfuel_coach.server:api --host 0.0.0.0 --port 8080 --reload

test:
	uv run pytest -v

eval-offline:
	uv run python evals/run_evals.py --mode offline

eval-live:
	uv run adk eval fitfuel_coach evals/fitfuel_golden.evalset.json --config_file_path evals/test_config.json --print_detailed_results

lint:
	uv run ruff check fitfuel_coach tests evals

tf-validate:
	cd terraform && terraform init -backend=false && terraform validate
