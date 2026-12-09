"""Zones API module for hass-mcp.

Zones are named places (home, work...) used for presence. Zones created in the UI are
managed through the WebSocket API; zones defined in YAML are read-only.
"""

import logging
from typing import Any

from app.core.cache.decorator import cached, invalidate_cache
from app.core.cache.ttl import TTL_VERY_LONG
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)


def _with_zone_id(zone: dict[str, Any]) -> dict[str, Any]:
    """Expose the storage ``id`` as ``zone_id`` too."""
    return {"zone_id": zone.get("id"), **zone} if isinstance(zone, dict) else zone


def _check_coordinates(
    latitude: float | None, longitude: float | None, radius: float | None
) -> str | None:
    """Return an error message if a coordinate or the radius is out of range."""
    if latitude is not None and not -90 <= latitude <= 90:
        return f"Latitude must be between -90 and 90, got: {latitude}"
    if longitude is not None and not -180 <= longitude <= 180:
        return f"Longitude must be between -180 and 180, got: {longitude}"
    if radius is not None and radius <= 0:
        return f"Radius must be positive, got: {radius}"
    return None


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="zones")
async def list_zones() -> list[dict[str, Any]]:
    """
    Get the zones created in the UI.

    Returns:
        List of zone dictionaries with zone_id, name, latitude, longitude, radius, icon
        and passive.

    Note:
        The home zone and zones defined in YAML are not in this list; they are visible
        as zone.* entities.
    """
    return [_with_zone_id(zone) for zone in await ws_command("zone/list") or []]


@handle_api_errors
@invalidate_cache(pattern="zones:*")
async def create_zone(
    name: str,
    latitude: float,
    longitude: float,
    radius: float,
    icon: str | None = None,
    passive: bool = False,
) -> dict[str, Any]:
    """
    Create a new zone.

    Args:
        name: Display name for the zone (required)
        latitude: Latitude coordinate (-90 to 90) (required)
        longitude: Longitude coordinate (-180 to 180) (required)
        radius: Zone radius in meters (required, must be positive)
        icon: Optional zone icon (e.g., 'mdi:home')
        passive: Whether the zone is passive (default: False)

    Returns:
        Created zone dictionary with its generated zone_id

    Examples:
        zone = await create_zone("Work", 37.7849, -122.4094, 200, "mdi:briefcase")
    """
    error = _check_coordinates(latitude, longitude, radius)
    if error:
        return {"error": error}
    zone = await ws_command(
        "zone/create",
        name=name,
        latitude=latitude,
        longitude=longitude,
        radius=radius,
        passive=passive,
        icon=icon or None,
    )
    return _with_zone_id(zone)


@handle_api_errors
@invalidate_cache(pattern="zones:*")
async def update_zone(
    zone_id: str,
    name: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    radius: float | None = None,
    icon: str | None = None,
    passive: bool | None = None,
) -> dict[str, Any]:
    """
    Update an existing zone.

    Args:
        zone_id: The zone ID to update
        name: Optional new name
        latitude: Optional new latitude (-90 to 90)
        longitude: Optional new longitude (-180 to 180)
        radius: Optional new radius in meters (must be positive)
        icon: Optional new icon
        passive: Optional new passive flag

    Returns:
        Updated zone dictionary
    """
    error = _check_coordinates(latitude, longitude, radius)
    if error:
        return {"error": error}
    fields = {
        "name": name,
        "latitude": latitude,
        "longitude": longitude,
        "radius": radius,
        "icon": icon,
        "passive": passive,
    }
    changes: dict[str, Any] = {k: v for k, v in fields.items() if v is not None}
    if not changes:
        return {
            "error": "At least one field (name, latitude, longitude, radius, icon, passive) "
            "must be provided"
        }
    return _with_zone_id(await ws_command("zone/update", zone_id=zone_id, **changes))


@handle_api_errors
@invalidate_cache(pattern="zones:*")
async def delete_zone(zone_id: str) -> dict[str, Any]:
    """
    Delete a zone.

    Args:
        zone_id: The zone ID to delete

    Returns:
        Status dictionary
    """
    await ws_command("zone/delete", zone_id=zone_id)
    return {"status": "deleted", "zone_id": zone_id}
