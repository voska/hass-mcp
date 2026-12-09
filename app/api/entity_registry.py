"""Entity and device registries (WebSocket API).

The registries hold what the states do not: which area and device an entity belongs to,
its labels, whether it is disabled or hidden, and its user-facing name.
"""

import logging
from typing import Any

from app.core.cache.decorator import cached, invalidate_cache
from app.core.cache.ttl import TTL_MEDIUM
from app.core.decorators import handle_api_errors
from app.core.websocket import NULL, ws_command

logger = logging.getLogger(__name__)

# Fields a caller may change on an entity or a device. A value of None clears the field.
ENTITY_FIELDS = (
    "name",
    "icon",
    "area_id",
    "new_entity_id",
    "labels",
    "aliases",
    "device_class",
    "disabled_by",
    "hidden_by",
)
DEVICE_FIELDS = ("name_by_user", "area_id", "labels", "disabled_by")


@cached(ttl=TTL_MEDIUM, key_prefix="registry")
async def list_entity_registry() -> list[dict[str, Any]]:
    """List every entity registry entry."""
    return await ws_command("config/entity_registry/list") or []


@cached(ttl=TTL_MEDIUM, key_prefix="registry")
async def list_device_registry() -> list[dict[str, Any]]:
    """List every device registry entry."""
    return await ws_command("config/device_registry/list") or []


@handle_api_errors
async def get_entity_registry_entry(entity_id: str) -> dict[str, Any]:
    """Get the registry entry of an entity (area, device, labels, disabled, hidden).

    Args:
        entity_id: The entity ID.

    Returns:
        The registry entry, or an error if the entity is not in the registry.
    """
    return await ws_command("config/entity_registry/get", entity_id=entity_id)


async def get_area_entity_ids(area_id: str) -> list[str]:
    """Return the IDs of the entities in an area.

    An entity is in an area when its own area is set to it, or when it has no area of
    its own and its device is in that area.
    """
    entities = await list_entity_registry()
    devices = await list_device_registry()
    device_area = {d.get("id"): d.get("area_id") for d in devices}
    result = []
    for entity in entities:
        area = entity.get("area_id") or device_area.get(entity.get("device_id"))
        if area == area_id:
            result.append(entity["entity_id"])
    return result


async def get_device_entity_ids(device_id: str) -> list[str]:
    """Return the IDs of the entities that belong to a device."""
    return [e["entity_id"] for e in await list_entity_registry() if e.get("device_id") == device_id]


def _changes(fields: tuple[str, ...], updates: dict[str, Any]) -> dict[str, Any]:
    """Keep the supported fields; None becomes an explicit null (clear the value)."""
    unknown = sorted(set(updates) - set(fields))
    if unknown:
        raise ValueError(
            f"Unsupported fields: {', '.join(unknown)}. Supported: {', '.join(fields)}"
        )
    return {key: (NULL if value is None else value) for key, value in updates.items()}


@handle_api_errors
@invalidate_cache(pattern="registry:*")
async def update_entity(entity_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Update the registry entry of an entity.

    Args:
        entity_id: The entity ID.
        updates: Fields to change: name, icon, area_id, new_entity_id (rename), labels,
            aliases, device_class, disabled_by ("user" to disable, None to enable),
            hidden_by ("user" to hide, None to show). None clears a field.

    Returns:
        The updated registry entry.
    """
    if not updates:
        return {"error": f"No changes given. Supported fields: {', '.join(ENTITY_FIELDS)}"}
    try:
        changes = _changes(ENTITY_FIELDS, updates)
    except ValueError as e:
        return {"error": str(e)}
    result = await ws_command("config/entity_registry/update", entity_id=entity_id, **changes)
    return (result or {}).get("entity_entry", result or {})


@handle_api_errors
@invalidate_cache(pattern="registry:*")
async def remove_entity(entity_id: str) -> dict[str, Any]:
    """Remove an entity from the registry.

    Only entities whose integration no longer provides them can be removed for good;
    the others come back when the integration reloads.
    """
    await ws_command("config/entity_registry/remove", entity_id=entity_id)
    return {"status": "removed", "entity_id": entity_id}


@handle_api_errors
@invalidate_cache(pattern="registry:*")
async def update_device(device_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Update a device.

    Args:
        device_id: The device ID.
        updates: Fields to change: name_by_user, area_id, labels,
            disabled_by ("user" to disable, None to enable). None clears a field.

    Returns:
        The updated device.
    """
    if not updates:
        return {"error": f"No changes given. Supported fields: {', '.join(DEVICE_FIELDS)}"}
    try:
        changes = _changes(DEVICE_FIELDS, updates)
    except ValueError as e:
        return {"error": str(e)}
    return await ws_command("config/device_registry/update", device_id=device_id, **changes) or {}


@handle_api_errors
@invalidate_cache(pattern="registry:*")
async def remove_device(device_id: str, config_entry_id: str | None = None) -> dict[str, Any]:
    """Remove a device from its integration.

    Args:
        device_id: The device ID.
        config_entry_id: The config entry to detach the device from. Defaults to the
            device's only config entry.

    Returns:
        Status dictionary. Integrations that do not support removal answer with an error.
    """
    if config_entry_id is None:
        devices = await list_device_registry()
        device = next((d for d in devices if d.get("id") == device_id), None)
        if device is None:
            return {"error": f"Device {device_id} not found"}
        entries = device.get("config_entries") or []
        if len(entries) != 1:
            return {
                "error": f"Device {device_id} has {len(entries)} config entries; "
                f"pass config_entry_id (one of: {', '.join(entries)})."
            }
        config_entry_id = entries[0]
    await ws_command(
        "config/device_registry/remove_config_entry",
        device_id=device_id,
        config_entry_id=config_entry_id,
    )
    return {"status": "removed", "device_id": device_id, "config_entry_id": config_entry_id}
