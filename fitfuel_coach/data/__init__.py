"""Synthetic reference datasets (recipes, exercises, personas) for FitFuel Coach."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent


def load_json_dataset(filename: str) -> list[dict[str, Any]]:
    """Load a strictly synthetic JSON catalog bundled with the package."""
    path = DATA_DIR / filename
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError(f"Expected list dataset in {filename}")
    return data
