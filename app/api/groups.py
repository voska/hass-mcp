"""Groups API module for hass-mcp (the legacy ``group`` integration)."""

import logging
import re
from typing import Any

from app.api.services import call_service
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

_OBJECT_ID = re.compile(r"^[a-z0-9_]+$")


def _object_id(group: str) -> str:
    return group.removeprefix("group.")


@handle_api_errors
async def list_groups() -> list[dict[str, Any]]:
    """List the groups with their members."""
    states = await ws_command("get_states")
    return [
        {
            "entity_id": state["entity_id"],
            "name": state.get("attributes", {}).get("friendly_name"),
            "state": state.get("state"),
            "entities": state.get("attributes", {}).get("entity_id", []),
            "all": state.get("attributes", {}).get("all", False),
        }
        for state in states or []
        if state.get("entity_id", "").startswith("group.")
    ]


@handle_api_errors
async def set_group(
    group: str,
    name: str | None = None,
    entities: list[str] | None = None,
    add_entities: list[str] | None = None,
    remove_entities: list[str] | None = None,
    icon: str | None = None,
    all_on: bool | None = None,
) -> dict[str, Any]:
    """Create a group or change one.

    Args:
        group: Object ID or entity ID, e.g. "kitchen_lights" or "group.kitchen_lights".
        entities: The complete list of members (replaces the current one).
        add_entities: Members to add.
        remove_entities: Members to remove.
        all_on: The group is on only when every member is on.
    """
    object_id = _object_id(group)
    if not _OBJECT_ID.match(object_id):
        return {"error": "group must be an object ID such as 'kitchen_lights'"}
    data: dict[str, Any] = {"object_id": object_id}
    for key, value in (
        ("name", name),
        ("entities", entities),
        ("add_entities", add_entities),
        ("remove_entities", remove_entities),
        ("icon", icon),
        ("all", all_on),
    ):
        if value is not None:
            data[key] = value
    if len(data) == 1:
        return {"error": "Nothing to set"}
    result = await call_service("group", "set", data)
    if isinstance(result, dict) and "error" in result:
        return result
    return {"status": "ok", "entity_id": f"group.{object_id}"}


@handle_api_errors
async def remove_group(group: str) -> dict[str, Any]:
    """Remove a group created through the group.set service."""
    object_id = _object_id(group)
    if not _OBJECT_ID.match(object_id):
        return {"error": "group must be an object ID such as 'kitchen_lights'"}
    result = await call_service("group", "remove", {"object_id": object_id})
    if isinstance(result, dict) and "error" in result:
        return result
    return {"status": "removed", "entity_id": f"group.{object_id}"}
