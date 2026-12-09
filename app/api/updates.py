"""Updates API module for hass-mcp: what can be updated, and installing it."""

import logging
from typing import Any

from app.api.services import call_service
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)


@handle_api_errors
async def list_updates(include_up_to_date: bool = False) -> dict[str, Any]:
    """List the update entities.

    Args:
        include_up_to_date: Also return what is already up to date.

    Returns:
        available: number of pending updates; updates: one entry per update entity.
    """
    states = await ws_command("get_states")
    updates = []
    for state in states or []:
        if not state.get("entity_id", "").startswith("update."):
            continue
        pending = state.get("state") == "on"
        if not pending and not include_up_to_date:
            continue
        attributes = state.get("attributes", {})
        updates.append(
            {
                "entity_id": state["entity_id"],
                "name": attributes.get("friendly_name"),
                "title": attributes.get("title"),
                "update_available": pending,
                "installed_version": attributes.get("installed_version"),
                "latest_version": attributes.get("latest_version"),
                "skipped_version": attributes.get("skipped_version"),
                "in_progress": attributes.get("in_progress"),
                "auto_update": attributes.get("auto_update"),
                "release_summary": attributes.get("release_summary"),
                "release_url": attributes.get("release_url"),
            }
        )
    updates.sort(key=lambda u: (not u["update_available"], str(u["name"]).lower()))
    return {
        "available": sum(1 for u in updates if u["update_available"]),
        "count": len(updates),
        "updates": updates,
    }


def _check(entity_id: str) -> str | None:
    if not entity_id.startswith("update."):
        return "entity_id must be an update entity, e.g. 'update.home_assistant_core_update'"
    return None


@handle_api_errors
async def install_update(
    entity_id: str, version: str | None = None, backup: bool = False
) -> dict[str, Any]:
    """Install an update.

    Args:
        entity_id: The update entity.
        version: A specific version, when the entity supports it.
        backup: Make a backup first, when the entity supports it.
    """
    error = _check(entity_id)
    if error:
        return {"error": error}
    data: dict[str, Any] = {"entity_id": entity_id}
    if version:
        data["version"] = version
    if backup:
        data["backup"] = True
    result = await call_service("update", "install", data)
    if isinstance(result, dict) and "error" in result:
        return result
    return {"status": "started", "entity_id": entity_id}


@handle_api_errors
async def skip_update(entity_id: str, clear: bool = False) -> dict[str, Any]:
    """Skip the pending version of an update, or clear a skipped version."""
    error = _check(entity_id)
    if error:
        return {"error": error}
    service = "clear_skipped" if clear else "skip"
    result = await call_service("update", service, {"entity_id": entity_id})
    if isinstance(result, dict) and "error" in result:
        return result
    return {"status": "cleared" if clear else "skipped", "entity_id": entity_id}
