"""To-do lists API module for hass-mcp."""

import logging
from typing import Any

from app.api.services import call_service
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

STATUSES = ("needs_action", "completed")


def _check(entity_id: str) -> str | None:
    if not entity_id or not entity_id.startswith("todo."):
        return "entity_id must be a to-do list, e.g. 'todo.shopping_list'"
    return None


@handle_api_errors
async def list_todo_lists() -> list[dict[str, Any]]:
    """List the to-do lists with their number of open items."""
    states = await ws_command("get_states")
    return [
        {
            "entity_id": state["entity_id"],
            "name": state.get("attributes", {}).get("friendly_name"),
            "open_items": state.get("state"),
        }
        for state in states or []
        if state.get("entity_id", "").startswith("todo.")
    ]


@handle_api_errors
async def get_todo_items(entity_id: str, status: str | None = None) -> dict[str, Any]:
    """Get the items of a to-do list.

    Args:
        entity_id: The to-do list.
        status: "needs_action" or "completed"; both when omitted.
    """
    error = _check(entity_id)
    if error:
        return {"error": error}
    if status and status not in STATUSES:
        return {"error": f"status must be one of {STATUSES}"}
    data: dict[str, Any] = {"entity_id": entity_id}
    if status:
        data["status"] = [status]
    result = await call_service("todo", "get_items", data, return_response=True)
    if isinstance(result, dict) and "error" in result:
        return result
    response = result.get("service_response", result) if isinstance(result, dict) else {}
    items = (response.get(entity_id) or {}).get("items", [])
    return {"entity_id": entity_id, "count": len(items), "items": items}


async def _call(service: str, data: dict[str, Any], status: str) -> dict[str, Any]:
    clean = {key: value for key, value in data.items() if value is not None}
    result = await call_service("todo", service, clean)
    if isinstance(result, dict) and "error" in result:
        return result
    return {"status": status, "entity_id": data["entity_id"], "item": data.get("item")}


@handle_api_errors
async def add_todo_item(
    entity_id: str,
    item: str,
    description: str | None = None,
    due_date: str | None = None,
    due_datetime: str | None = None,
) -> dict[str, Any]:
    """Add an item to a to-do list."""
    error = _check(entity_id)
    if error:
        return {"error": error}
    if not item:
        return {"error": "item is required"}
    return await _call(
        "add_item",
        {
            "entity_id": entity_id,
            "item": item,
            "description": description,
            "due_date": due_date,
            "due_datetime": due_datetime,
        },
        "added",
    )


@handle_api_errors
async def update_todo_item(
    entity_id: str,
    item: str,
    rename: str | None = None,
    status: str | None = None,
    description: str | None = None,
    due_date: str | None = None,
    due_datetime: str | None = None,
) -> dict[str, Any]:
    """Rename an item, mark it completed or open, or change its details.

    Args:
        item: The item's current name or uid.
    """
    error = _check(entity_id)
    if error:
        return {"error": error}
    if status and status not in STATUSES:
        return {"error": f"status must be one of {STATUSES}"}
    if all(v is None for v in (rename, status, description, due_date, due_datetime)):
        return {"error": "Nothing to update"}
    return await _call(
        "update_item",
        {
            "entity_id": entity_id,
            "item": item,
            "rename": rename,
            "status": status,
            "description": description,
            "due_date": due_date,
            "due_datetime": due_datetime,
        },
        "updated",
    )


@handle_api_errors
async def remove_todo_item(entity_id: str, item: str) -> dict[str, Any]:
    """Remove an item from a to-do list."""
    error = _check(entity_id)
    if error:
        return {"error": error}
    return await _call("remove_item", {"entity_id": entity_id, "item": item}, "removed")
