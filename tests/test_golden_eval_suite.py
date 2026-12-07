"""Automated regression test executing the golden dataset (offline always; live when opted-in)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from evals.run_evals import DEFAULT_EVALSET, run_live_adk_eval, run_offline_golden_eval


def test_offline_golden_evaluation_suite_passes():
    report = run_offline_golden_eval()
    assert report["total"] >= 6
    assert report["passed"] == report["total"], f"Golden eval regressions: {report['cases']}"
    assert report["score"] == 1.0


def test_golden_evalset_conforms_to_adk_evalset_schema():
    eval_set_mod = pytest.importorskip("google.adk.evaluation.eval_set")
    raw = json.loads(Path(DEFAULT_EVALSET).read_text(encoding="utf-8"))
    parsed = eval_set_mod.EvalSet.model_validate(raw)
    assert parsed.eval_set_id == "fitfuel_coach_golden_v1"
    assert len(parsed.eval_cases) >= 6


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_LIVE_EVALS") != "1",
    reason="Set RUN_LIVE_EVALS=1 with GEMINI_API_KEY configured to execute live ADK AgentEvaluator.",
)
async def test_live_adk_agent_evaluator():
    await run_live_adk_eval()
