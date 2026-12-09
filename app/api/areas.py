"""Areas API module for hass-mcp.

Areas live in a registry that is only reachable through the WebSocket API.
"""

import logging
from typing import Any

from app.api.entities import get_entities
from app.api.entity_registry import get_area_entity_ids
from app.core.cache.decorator import cached, invalidate_cache
from app.core.cache.ttl import TTL_MEDIUM, TTL_VERY_LONG
from app.core.decorators import handle_api_errors
from app.core.websocket import NULL, ws_command

logger = logging.getLogger(__name__)


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="areas")
async def get_areas() -> list[dict[str, Any]]:
    """
    Get the list of all areas.

    Returns:
        List of area dictionaries with area_id, name, aliases, floor_id, icon, labels
        and picture.

    Examples:
        areas = await get_areas()
    """
    return await ws_command("config/area_registry/list") or []


@handle_api_errors
@cached(ttl=TTL_MEDIUM, key_prefix="areas")
async def get_area_entities(area_id: str) -> list[dict[str, Any]]:
    """
    Get all entities in an area.

    An entity is in an area when it is assigned to it, or when its device is and the
    entity has no area of its own.

    Args:
        area_id: The area ID.

    Returns:
        List of entity states (lean format).
    """
    entity_ids = set(await get_area_entity_ids(area_id))
    if not entity_ids:
        return []
    # limit=0: every state, the default would stop at the first 100.
    all_entities = await get_entities(lean=True, limit=0)
    if isinstance(all_entities, dict) and "error" in all_entities:
        return [all_entities]
    return [e for e in all_entities if e.get("entity_id") in entity_ids]


def _area_fields(
    aliases: list[str] | None,
    picture: str | None,
    floor_id: str | None,
    icon: str | None,
    labels: list[str] | None,
) -> dict[str, Any]:
    """Collect the optional area fields that were given."""
    fields = {
        "aliases": aliases,
        "picture": picture,
        "floor_id": floor_id,
        "icon": icon,
        "labels": labels,
    }
    return {key: value for key, value in fields.items() if value is not None}


@handle_api_errors
@invalidate_cache(pattern="areas:*")
async def create_area(
    name: str,
    aliases: list[str] | None = None,
    picture: str | None = None,
    floor_id: str | None = None,
    icon: str | None = None,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    """
    Create a new area.

    Args:
        name: Display name for the area (required)
        aliases: Optional list of aliases for the area
        picture: Optional path to area picture
        floor_id: Optional floor the area is on
        icon: Optional icon (e.g. 'mdi:sofa')
        labels: Optional list of label IDs

    Returns:
        Created area dictionary with its generated area_id

    Examples:
        area = await create_area("Living Room", aliases=["lounge"], floor_id="ground_floor")
    """
    return await ws_command(
        "config/area_registry/create",
        name=name,
        **_area_fields(aliases, picture, floor_id, icon, labels),
    )


@handle_api_errors
@invalidate_cache(pattern="areas:*")
async def update_area(
    area_id: str,
    name: str | None = None,
    aliases: list[str] | None = None,
    picture: str | None = None,
    floor_id: str | None = None,
    icon: str | None = None,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    """
    Update an existing area.

    Args:
        area_id: The area ID to update
        name: Optional new name for the area
        aliases: Optional new list of aliases (replaces existing)
        picture: Optional new picture path
        floor_id: Optional new floor; an empty string removes the area from its floor
        icon: Optional new icon
        labels: Optional new list of label IDs (replaces existing)

    Returns:
        Updated area dictionary

    Examples:
        area = await update_area("living_room", name="Family Room", floor_id="ground_floor")
    """
    fields = _area_fields(aliases, picture, floor_id, icon, labels)
    if name:
        fields["name"] = name
    if not fields:
        return {
            "error": "At least one field (name, aliases, picture, floor_id, icon, labels) "
            "must be provided"
        }
    if fields.get("floor_id") == "":
        fields["floor_id"] = NULL
    return await ws_command("config/area_registry/update", area_id=area_id, **fields)


@handle_api_errors
@invalidate_cache(pattern="areas:*")
async def delete_area(area_id: str) -> dict[str, Any]:
    """
    Delete an area. Its devices and entities are kept and become unassigned.

    Args:
        area_id: The area ID to delete

    Returns:
        Status dictionary
    """
    await ws_command("config/area_registry/delete", area_id=area_id)
    return {"status": "deleted", "area_id": area_id}


@handle_api_errors
async def get_area_summary() -> dict[str, Any]:
    """
    Get a summary of all areas with entity counts by domain.

    Returns:
        Dictionary with total_areas and, per area, its name, entity_count and
        domain_counts.
    """
    areas = await get_areas()
    if areas and isinstance(areas[0], dict) and "error" in areas[0]:
        return areas[0]

    summary: dict[str, Any] = {"total_areas": len(areas), "areas": {}}
    for area in areas:
        area_id = area.get("area_id")
        if not area_id:
            continue
        entity_ids = await get_area_entity_ids(area_id)
        domain_counts: dict[str, int] = {}
        for entity_id in entity_ids:
            domain = entity_id.split(".")[0]
            domain_counts[domain] = domain_counts.get(domain, 0) + 1
        summary["areas"][area_id] = {
            "name": area.get("name"),
            "floor_id": area.get("floor_id"),
            "entity_count": len(entity_ids),
            "domain_counts": domain_counts,
        }
    return summary
