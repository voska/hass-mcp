"""Devices API module for hass-mcp.

Devices live in a registry that is only reachable through the WebSocket API.
"""

import logging
from typing import Any

from app.api.entities import get_entity_state
from app.api.entity_registry import get_device_entity_ids, list_device_registry
from app.core.cache.decorator import cached
from app.core.cache.ttl import TTL_LONG, TTL_MEDIUM
from app.core.decorators import handle_api_errors

logger = logging.getLogger(__name__)


def _integration(device: dict[str, Any]) -> str | None:
    """Return the integration that identifies a device, e.g. 'hue'."""
    identifiers = device.get("identifiers") or []
    if identifiers and len(identifiers[0]) > 0:
        return identifiers[0][0]
    return None


@handle_api_errors
@cached(ttl=TTL_LONG, key_prefix="devices")
async def get_devices(domain: str | None = None) -> list[dict[str, Any]]:
    """
    Get the list of all devices, optionally filtered by integration.

    Args:
        domain: Optional integration domain to filter by (e.g. 'hue', 'zwave_js')

    Returns:
        List of device dictionaries with id, name, name_by_user, manufacturer, model,
        area_id, labels, disabled_by, identifiers and config_entries.

    Examples:
        domain=None - get all devices
        domain="hue" - get only Hue devices
    """
    devices = await list_device_registry()
    if domain:
        devices = [device for device in devices if _integration(device) == domain]
    return devices


@handle_api_errors
@cached(ttl=TTL_LONG, key_prefix="devices")
async def get_device_details(device_id: str) -> dict[str, Any]:
    """
    Get a device and the IDs of its entities.

    Args:
        device_id: The device ID

    Returns:
        The device dictionary with an added "entities" list, or an error if not found.
    """
    devices = await list_device_registry()
    device = next((d for d in devices if d.get("id") == device_id), None)
    if device is None:
        return {"error": f"Device {device_id} not found"}
    return {**device, "entities": await get_device_entity_ids(device_id)}


@handle_api_errors
async def get_device_entities(device_id: str) -> list[dict[str, Any]]:
    """
    Get the states of all entities belonging to a device.

    Args:
        device_id: The device ID

    Returns:
        List of entity states (lean format).
    """
    device = await get_device_details(device_id)
    if isinstance(device, dict) and "error" in device:
        return [device]

    entities = []
    for entity_id in device.get("entities", []):
        entities.append(await get_entity_state(entity_id, lean=True))
    return entities


@handle_api_errors
@cached(ttl=TTL_MEDIUM, key_prefix="devices")
async def get_device_statistics() -> dict[str, Any]:
    """
    Get statistics about all devices.

    Returns:
        Dictionary with total_devices, counts by manufacturer, model and integration,
        and the number of disabled devices.
    """
    devices = await get_devices()
    if devices and isinstance(devices[0], dict) and "error" in devices[0]:
        return devices[0]

    stats: dict[str, Any] = {
        "total_devices": len(devices),
        "by_manufacturer": {},
        "by_model": {},
        "by_integration": {},
        "disabled_devices": 0,
    }
    for device in devices:
        manufacturer = device.get("manufacturer") or "Unknown"
        model = device.get("model") or "Unknown"
        stats["by_manufacturer"][manufacturer] = stats["by_manufacturer"].get(manufacturer, 0) + 1
        stats["by_model"][model] = stats["by_model"].get(model, 0) + 1
        integration = _integration(device)
        if integration:
            stats["by_integration"][integration] = stats["by_integration"].get(integration, 0) + 1
        if device.get("disabled_by"):
            stats["disabled_devices"] += 1
    return stats
