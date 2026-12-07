"""FitFuel Coach: thin-slice multi-agent High-Protein Diet & Workout Coach built with ADK."""

from __future__ import annotations

from typing import Any

__all__ = ["app", "root_agent"]


def __getattr__(name: str) -> Any:
    """Lazily expose ADK `app` and `root_agent` without forcing eager side effects on submodule imports."""
    if name in {"app", "root_agent"}:
        from fitfuel_coach import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
