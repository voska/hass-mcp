"""Dashboards (Lovelace) API module for hass-mcp.

Dashboards, their configuration and their resources are only available over the
WebSocket API.
"""

import logging
from typing import Any

from app.core.cache.decorator import cached, invalidate_cache
from app.core.cache.ttl import TTL_MEDIUM
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

DASHBOARD_FIELDS = ("title", "icon", "show_in_sidebar", "require_admin")


@handle_api_errors
@cached(ttl=TTL_MEDIUM, key_prefix="dashboards")
async def list_dashboards() -> list[dict[str, Any]]:
    """List the dashboards, the default one first.

    Returns:
        Dashboards with id, url_path, title, icon, mode ("storage" or "yaml"),
        show_in_sidebar and require_admin. The default dashboard has url_path None.
    """
    dashboards = await ws_command("lovelace/dashboards/list")
    default = {"id": "lovelace", "url_path": None, "title": "Overview", "mode": "default"}
    return [default, *(dashboards or [])]


def _summarize_view(index: int, view: dict[str, Any]) -> dict[str, Any]:
    """Describe a view without its cards."""
    sections = view.get("sections") or []
    cards = list(view.get("cards") or [])
    for section in sections:
        cards.extend(section.get("cards") or [])
    return {
        "index": index,
        "title": view.get("title"),
        "path": view.get("path"),
        "icon": view.get("icon"),
        "type": view.get("type", "masonry"),
        "sections": len(sections),
        "cards": len(cards),
        "card_types": sorted({str(card.get("type", "")) for card in cards}),
    }


@handle_api_errors
async def get_dashboard_config(
    url_path: str | None = None, view: str | int | None = None, full: bool = False
) -> dict[str, Any]:
    """Get the configuration of a dashboard.

    Args:
        url_path: The dashboard's url_path; None for the default dashboard.
        view: A view's path, title or index. When given, that view is returned in full.
        full: Return the whole configuration. It can be very large.

    Returns:
        By default a summary: one entry per view with its title, path and card types.
    """
    config = await ws_command("lovelace/config", url_path=url_path)
    if not isinstance(config, dict):
        return {"error": "Dashboard has no configuration"}
    if "strategy" in config and "views" not in config:
        return {"url_path": url_path, "strategy": config["strategy"], "views": []}
    views = config.get("views") or []

    if view is not None:
        for index, item in enumerate(views):
            if str(view) in (str(index), str(item.get("path")), str(item.get("title"))):
                return {"url_path": url_path, "index": index, "view": item}
        return {"error": f"View '{view}' not found in dashboard"}
    if full:
        return {"url_path": url_path, "config": config}
    return {
        "url_path": url_path,
        "title": config.get("title"),
        "view_count": len(views),
        "views": [_summarize_view(index, item) for index, item in enumerate(views)],
    }


@handle_api_errors
async def save_dashboard_config(url_path: str | None, config: dict[str, Any]) -> dict[str, Any]:
    """Replace the whole configuration of a storage-mode dashboard.

    Args:
        url_path: The dashboard's url_path; None for the default dashboard.
        config: The complete configuration, with its "views".
    """
    if not isinstance(config, dict) or ("views" not in config and "strategy" not in config):
        return {"error": "config must be a dashboard configuration with 'views' or 'strategy'"}
    await ws_command("lovelace/config/save", url_path=url_path, config=config)
    return {"status": "saved", "url_path": url_path}


@handle_api_errors
@invalidate_cache(pattern="dashboards:*")
async def create_dashboard(
    url_path: str,
    title: str,
    icon: str | None = None,
    show_in_sidebar: bool = True,
    require_admin: bool = False,
) -> dict[str, Any]:
    """Create a storage-mode dashboard.

    Args:
        url_path: URL path of the dashboard; Home Assistant requires a hyphen in it.
        title: Title shown in the sidebar.
    """
    if "-" not in url_path:
        return {"error": "url_path must contain a hyphen, e.g. 'energy-view'"}
    return await ws_command(
        "lovelace/dashboards/create",
        url_path=url_path,
        title=title,
        icon=icon,
        show_in_sidebar=show_in_sidebar,
        require_admin=require_admin,
        mode="storage",
    )


@handle_api_errors
@invalidate_cache(pattern="dashboards:*")
async def update_dashboard(dashboard_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Update a dashboard's title, icon, show_in_sidebar or require_admin."""
    unknown = sorted(set(updates) - set(DASHBOARD_FIELDS))
    if unknown:
        return {"error": f"Unknown fields: {', '.join(unknown)}. Valid: {DASHBOARD_FIELDS}"}
    if not updates:
        return {"error": "No fields to update"}
    return await ws_command("lovelace/dashboards/update", dashboard_id=dashboard_id, **updates)


@handle_api_errors
@invalidate_cache(pattern="dashboards:*")
async def delete_dashboard(dashboard_id: str) -> dict[str, Any]:
    """Delete a storage-mode dashboard and its configuration."""
    await ws_command("lovelace/dashboards/delete", dashboard_id=dashboard_id)
    return {"status": "deleted", "dashboard_id": dashboard_id}


@handle_api_errors
async def list_resources() -> list[dict[str, Any]]:
    """List the dashboard resources (custom cards and modules)."""
    return await ws_command("lovelace/resources") or []


@handle_api_errors
async def create_resource(url: str, res_type: str = "module") -> dict[str, Any]:
    """Add a dashboard resource.

    Args:
        url: URL of the resource, e.g. "/hacsfiles/button-card/button-card.js".
        res_type: "module", "js" or "css".
    """
    if res_type not in ("module", "js", "css"):
        return {"error": "res_type must be 'module', 'js' or 'css'"}
    return await ws_command("lovelace/resources/create", url=url, res_type=res_type)


@handle_api_errors
async def update_resource(
    resource_id: str, url: str | None = None, res_type: str | None = None
) -> dict[str, Any]:
    """Change the URL or type of a dashboard resource."""
    if url is None and res_type is None:
        return {"error": "No fields to update"}
    return await ws_command(
        "lovelace/resources/update", resource_id=resource_id, url=url, res_type=res_type
    )


@handle_api_errors
async def delete_resource(resource_id: str) -> dict[str, Any]:
    """Remove a dashboard resource."""
    await ws_command("lovelace/resources/delete", resource_id=resource_id)
    return {"status": "deleted", "resource_id": resource_id}
