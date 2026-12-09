"""Floors API module for hass-mcp.

Floors group areas (ground floor, first floor...). They live in a registry that is only
reachable through the WebSocket API.
"""

import logging
from typing import Any

from app.core.cache.decorator import cached, invalidate_cache
from app.core.cache.ttl import TTL_VERY_LONG
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

FLOOR_FIELDS = ("name", "level", "icon", "aliases")


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="floors")
async def get_floors() -> list[dict[str, Any]]:
    """
    Get the list of all floors.

    Returns:
        List of floor dictionaries with floor_id, name, level, icon and aliases.
    """
    return await ws_command("config/floor_registry/list") or []


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="floors")
async def get_floor(floor_id: str) -> dict[str, Any] | None:
    """
    Get a floor by its ID.

    Args:
        floor_id: The floor ID.

    Returns:
        The floor dictionary, or None if it does not exist.
    """
    floors = await get_floors()
    for floor in floors:
        if floor.get("floor_id") == floor_id:
            return floor
    return None


@handle_api_errors
async def get_areas_on_floor(floor_id: str) -> list[dict[str, Any]]:
    """
    Get the areas on a floor.

    Args:
        floor_id: The floor ID.

    Returns:
        List of area dictionaries with area_id, name and floor_id.
    """
    areas = await ws_command("config/area_registry/list") or []
    return [
        {"area_id": a.get("area_id"), "name": a.get("name"), "floor_id": a.get("floor_id")}
        for a in areas
        if a.get("floor_id") == floor_id
    ]


@handle_api_errors
@invalidate_cache(pattern="floors:*")
async def create_floor(
    name: str,
    level: int | None = None,
    icon: str | None = None,
    aliases: list[str] | None = None,
) -> dict[str, Any]:
    """
    Create a floor.

    Args:
        name: Display name (required).
        level: Optional level number (0 = ground floor, negative = basement).
        icon: Optional icon (e.g. 'mdi:home-floor-1').
        aliases: Optional list of aliases.

    Returns:
        The created floor with its generated floor_id.
    """
    return await ws_command(
        "config/floor_registry/create", name=name, level=level, icon=icon, aliases=aliases
    )


@handle_api_errors
@invalidate_cache(pattern="floors:*")
async def update_floor(floor_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """
    Update a floor.

    Args:
        floor_id: The floor ID.
        updates: Fields to change: name, level, icon, aliases.

    Returns:
        The updated floor.
    """
    changes = {k: v for k, v in updates.items() if k in FLOOR_FIELDS and v is not None}
    if not changes:
        return {"error": f"At least one field ({', '.join(FLOOR_FIELDS)}) must be provided"}
    return await ws_command("config/floor_registry/update", floor_id=floor_id, **changes)


@handle_api_errors
@invalidate_cache(pattern="floors:*")
async def delete_floor(floor_id: str) -> dict[str, Any]:
    """
    Delete a floor. Its areas are kept and become unassigned.

    Args:
        floor_id: The floor ID.

    Returns:
        Status dictionary.
    """
    await ws_command("config/floor_registry/delete", floor_id=floor_id)
    return {"status": "deleted", "floor_id": floor_id}
