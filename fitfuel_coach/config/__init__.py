"""Configuration and secure secret resolution for FitFuel Coach."""

from fitfuel_coach.config.secrets import SecretManagerProvider, get_secret_provider
from fitfuel_coach.config.settings import (
    CompactionSettings,
    FitFuelSettings,
    ModelRoutingSettings,
    get_settings,
)

__all__ = [
    "CompactionSettings",
    "FitFuelSettings",
    "ModelRoutingSettings",
    "SecretManagerProvider",
    "get_secret_provider",
    "get_settings",
]
