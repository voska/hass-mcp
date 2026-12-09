"""Energy dashboard API module for hass-mcp."""

import logging
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)


@handle_api_errors
async def get_energy_preferences() -> dict[str, Any]:
    """Get the energy dashboard configuration: sources and tracked devices.

    The statistic IDs it returns (stat_energy_from, stat_consumption...) can be passed
    to get_history with source="statistics".
    """
    return await ws_command("energy/get_prefs")


@handle_api_errors
async def validate_energy_preferences() -> dict[str, Any]:
    """Check the energy dashboard configuration for problems."""
    return await ws_command("energy/validate")


PREFERENCE_KEYS = (
    "energy_sources",
    "device_consumption",
    "device_consumption_water",
    "device_consumption_gas",
)


@handle_api_errors
async def save_energy_preferences(preferences: dict[str, Any]) -> dict[str, Any]:
    """Replace parts of the energy dashboard configuration.

    Args:
        preferences: One or more of energy_sources, device_consumption,
            device_consumption_water, device_consumption_gas. Each key given replaces
            its whole list; the keys left out are kept.
    """
    unknown = sorted(set(preferences) - set(PREFERENCE_KEYS))
    if unknown or not preferences:
        return {"error": f"Give keys among {PREFERENCE_KEYS}; unknown: {unknown or 'none'}"}
    if not all(isinstance(value, list) for value in preferences.values()):
        return {"error": "Each key must hold a list"}
    return await ws_command("energy/save_prefs", **preferences)
