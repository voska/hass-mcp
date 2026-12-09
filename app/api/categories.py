"""Categories API module for hass-mcp.

Categories group automations, scripts, scenes or helpers in the settings tables. Each
scope has its own list.
"""

import logging
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import NULL, ws_command

logger = logging.getLogger(__name__)

SCOPES = ("automation", "script", "scene", "helpers")


def _check(scope: str) -> str | None:
    if scope not in SCOPES:
        return f"scope must be one of {', '.join(SCOPES)}"
    return None


@handle_api_errors
async def list_categories(scope: str = "automation") -> list[dict[str, Any]]:
    """List the categories of a scope ("automation", "script", "scene" or "helpers")."""
    error = _check(scope)
    if error:
        return [{"error": error}]
    categories = await ws_command("config/category_registry/list", scope=scope)
    return [{**category, "scope": scope} for category in categories or []]


@handle_api_errors
async def create_category(scope: str, name: str, icon: str | None = None) -> dict[str, Any]:
    """Create a category in a scope."""
    error = _check(scope)
    if error:
        return {"error": error}
    return await ws_command("config/category_registry/create", scope=scope, name=name, icon=icon)


@handle_api_errors
async def update_category(
    scope: str, category_id: str, name: str | None = None, icon: str | None = None
) -> dict[str, Any]:
    """Rename a category or change its icon. An empty icon removes it."""
    error = _check(scope)
    if error:
        return {"error": error}
    if name is None and icon is None:
        return {"error": "No fields to update"}
    return await ws_command(
        "config/category_registry/update",
        scope=scope,
        category_id=category_id,
        name=name,
        icon=NULL if icon == "" else icon,
    )


@handle_api_errors
async def delete_category(scope: str, category_id: str) -> dict[str, Any]:
    """Delete a category."""
    error = _check(scope)
    if error:
        return {"error": error}
    await ws_command("config/category_registry/delete", scope=scope, category_id=category_id)
    return {"status": "deleted", "scope": scope, "category_id": category_id}
