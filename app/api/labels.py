"""Labels API module for hass-mcp.

Labels tag entities, devices, areas and automations. They live in a registry that is
only reachable through the WebSocket API.
"""

import logging
from typing import Any

from app.api.entity_registry import list_device_registry, list_entity_registry
from app.core.cache.decorator import cached, invalidate_cache
from app.core.cache.ttl import TTL_VERY_LONG
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

LABEL_FIELDS = ("name", "color", "icon", "description")


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="labels")
async def get_labels() -> list[dict[str, Any]]:
    """
    Get the list of all labels.

    Returns:
        List of label dictionaries with label_id, name, color, icon and description.
    """
    return await ws_command("config/label_registry/list") or []


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="labels")
async def get_label(label_id: str) -> dict[str, Any] | None:
    """
    Get a label by its ID.

    Args:
        label_id: The label ID.

    Returns:
        The label dictionary, or None if it does not exist.
    """
    labels = await get_labels()
    for label in labels:
        if label.get("label_id") == label_id:
            return label
    return None


@handle_api_errors
async def get_entities_with_label(label_id: str) -> list[dict[str, Any]]:
    """
    Get the entities carrying a label, directly or through their device.

    Args:
        label_id: The label ID.

    Returns:
        List of dictionaries with entity_id, name and how the label applies
        ("entity" or "device").
    """
    devices = await list_device_registry()
    labelled_devices = {d.get("id") for d in devices if label_id in (d.get("labels") or [])}
    result = []
    for entity in await list_entity_registry():
        if label_id in (entity.get("labels") or []):
            via = "entity"
        elif entity.get("device_id") in labelled_devices:
            via = "device"
        else:
            continue
        result.append(
            {
                "entity_id": entity.get("entity_id"),
                "name": entity.get("name") or entity.get("original_name"),
                "via": via,
            }
        )
    return result


@handle_api_errors
@invalidate_cache(pattern="labels:*")
async def create_label(
    name: str,
    color: str | None = None,
    icon: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """
    Create a label.

    Args:
        name: Display name (required).
        color: Optional color name (e.g. 'red', 'indigo') or hex value.
        icon: Optional icon (e.g. 'mdi:tag').
        description: Optional description.

    Returns:
        The created label with its generated label_id.
    """
    return await ws_command(
        "config/label_registry/create", name=name, color=color, icon=icon, description=description
    )


@handle_api_errors
@invalidate_cache(pattern="labels:*")
async def update_label(label_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """
    Update a label.

    Args:
        label_id: The label ID.
        updates: Fields to change: name, color, icon, description.

    Returns:
        The updated label.
    """
    changes = {k: v for k, v in updates.items() if k in LABEL_FIELDS and v is not None}
    if not changes:
        return {"error": f"At least one field ({', '.join(LABEL_FIELDS)}) must be provided"}
    return await ws_command("config/label_registry/update", label_id=label_id, **changes)


@handle_api_errors
@invalidate_cache(pattern="labels:*")
async def delete_label(label_id: str) -> dict[str, Any]:
    """
    Delete a label. It is removed from everything that carried it.

    Args:
        label_id: The label ID.

    Returns:
        Status dictionary.
    """
    await ws_command("config/label_registry/delete", label_id=label_id)
    return {"status": "deleted", "label_id": label_id}
