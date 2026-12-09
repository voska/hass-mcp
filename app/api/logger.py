"""Logger API module for hass-mcp: read and change log levels."""

import logging
import re
from typing import Any

from app.api.services import call_service
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

LEVELS = {0: "NOTSET", 10: "DEBUG", 20: "INFO", 30: "WARNING", 40: "ERROR", 50: "CRITICAL"}
LEVEL_NAMES = ("debug", "info", "warning", "error", "critical", "notset")
_LOGGER_NAME = re.compile(r"^[A-Za-z0-9_.]+$")


@handle_api_errors
async def get_log_levels(only_changed: bool = True) -> dict[str, Any]:
    """Get the log level of the integrations.

    Args:
        only_changed: Only the integrations whose level differs from the level most of
            them have (default); all of them otherwise.
    """
    info = await ws_command("logger/log_info") or []
    levels = {i["domain"]: LEVELS.get(i.get("level"), str(i.get("level"))) for i in info}
    counts: dict[str, int] = {}
    for level in levels.values():
        counts[level] = counts.get(level, 0) + 1
    default = max(counts, key=lambda name: counts[name]) if counts else None
    if only_changed:
        levels = {domain: level for domain, level in levels.items() if level != default}
    return {
        "default_level": default,
        "by_level": counts,
        "count": len(levels),
        "levels": dict(sorted(levels.items())),
    }


@handle_api_errors
async def set_log_level(logger_name: str, level: str) -> dict[str, Any]:
    """Set a log level until the next restart.

    Args:
        logger_name: An integration ("mqtt") or a logger
            ("homeassistant.components.mqtt", "custom_components.foo").
        level: "debug", "info", "warning", "error", "critical" or "notset".
    """
    if level.lower() not in LEVEL_NAMES:
        return {"error": f"level must be one of {', '.join(LEVEL_NAMES)}"}
    if not _LOGGER_NAME.match(logger_name):
        return {"error": "logger_name must be an integration or a dotted logger name"}
    if "." not in logger_name:
        logger_name = f"homeassistant.components.{logger_name}"
    result = await call_service("logger", "set_level", {logger_name: level.lower()})
    if isinstance(result, dict) and "error" in result:
        return result
    return {"status": "set", "logger": logger_name, "level": level.lower()}


@handle_api_errors
async def get_themes() -> dict[str, Any]:
    """Get the frontend themes: their names and the default ones."""
    result = await ws_command("frontend/get_themes") or {}
    return {
        "themes": sorted(result.get("themes") or {}),
        "default_theme": result.get("default_theme"),
        "default_dark_theme": result.get("default_dark_theme"),
    }
