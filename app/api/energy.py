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
