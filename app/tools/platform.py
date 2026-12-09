"""MCP tools for dashboards, the Supervisor, updates, to-do lists, cameras and HACS."""

import logging
from typing import Any

from mcp.server.fastmcp import Image

from app.api import camera, dashboards, hacs, radios, supervisor, todo, updates
from app.api import logger as log_levels

logger = logging.getLogger(__name__)


async def get_dashboard(
    url_path: str | None = None, view: str | None = None, full: bool = False
) -> dict[str, Any]:
    """
    Read a dashboard (Lovelace) configuration. Use list_items(item_type="dashboard") to
    find the dashboards.

    Args:
        url_path: The dashboard's url_path, e.g. "energy-view". Omit for the default
            dashboard.
        view: A view's path, title or index. Returns that view with all its cards.
        full: Return the complete configuration. It can be very large: prefer reading
            the summary first, then one view.

    Returns:
        By default a summary: for each view its index, title, path, number of cards and
        card types.

    Examples:
        (no arguments) - summary of the default dashboard
        url_path="energy-view", view="0" - first view of a dashboard, in full
    """
    return await dashboards.get_dashboard_config(url_path, view, full)


async def manage_dashboard(  # noqa: PLR0911
    action: str,
    url_path: str | None = None,
    config: dict[str, Any] | None = None,
    dashboard_id: str | None = None,
    resource_id: str | None = None,
) -> dict[str, Any]:
    """
    Change dashboards and their resources.

    Args:
        action: One of:
            - "save_config": Replace the whole configuration of a dashboard (url_path,
              config). Read it first with get_dashboard(full=True), change it, save it.
            - "create": Create a dashboard (url_path with a hyphen; config: title, icon,
              show_in_sidebar, require_admin)
            - "update": Change a dashboard's settings (dashboard_id; config: title, icon,
              show_in_sidebar, require_admin)
            - "delete": Delete a dashboard (dashboard_id)
            - "add_resource": Add a custom card or module (config: url, res_type =
              "module", "js" or "css")
            - "update_resource": Change a resource (resource_id; config: url, res_type)
            - "delete_resource": Remove a resource (resource_id)
        url_path: The dashboard's url_path; omit for the default dashboard.
        config: See each action.
        dashboard_id: The dashboard's id, from list_items(item_type="dashboard").
        resource_id: The resource's id, from list_items(item_type="dashboard_resource").

    Note:
        "save_config" replaces everything: a view left out of config is deleted.
        Dashboards in YAML mode cannot be changed.
    """
    config = config or {}
    if action == "save_config":
        return await dashboards.save_dashboard_config(url_path, config)
    if action == "create":
        if not url_path or not config.get("title"):
            return {"error": "url_path and config.title are required"}
        return await dashboards.create_dashboard(
            url_path,
            config["title"],
            config.get("icon"),
            config.get("show_in_sidebar", True),
            config.get("require_admin", False),
        )
    if action in ("update", "delete") and not dashboard_id:
        return {"error": "dashboard_id is required"}
    if action == "update":
        return await dashboards.update_dashboard(str(dashboard_id), config)
    if action == "delete":
        return await dashboards.delete_dashboard(str(dashboard_id))
    if action == "add_resource":
        if not config.get("url"):
            return {"error": "config.url is required"}
        return await dashboards.create_resource(config["url"], config.get("res_type", "module"))
    if action in ("update_resource", "delete_resource") and not resource_id:
        return {"error": "resource_id is required"}
    if action == "update_resource":
        return await dashboards.update_resource(
            str(resource_id), config.get("url"), config.get("res_type")
        )
    if action == "delete_resource":
        return await dashboards.delete_resource(str(resource_id))
    return {
        "error": "Invalid action. Valid: save_config, create, update, delete, add_resource, "
        "update_resource, delete_resource"
    }


async def manage_addon(action: str, slug: str, lines: int = 100) -> dict[str, Any]:
    """
    Inspect and control add-ons (Home Assistant OS and Supervised only). Use
    list_items(item_type="addon") to find the slugs.

    Args:
        action: One of:
            - "info": State, version, options, ports and resource use
            - "logs": The last log lines
            - "start", "stop", "restart": Control the add-on
            - "update": Update the add-on to its latest version
        slug: The add-on slug, e.g. "core_mosquitto".
        lines: For "logs": number of lines from the end (default 100, at most 1000).

    Examples:
        action="logs", slug="core_mosquitto", lines=50
        action="restart", slug="a0d7b954_nodered"
    """
    if action == "info":
        return await supervisor.get_addon_info(slug)
    if action == "logs":
        return await supervisor.get_addon_logs(slug, lines)
    if action in supervisor.ADDON_ACTIONS:
        return await supervisor.addon_action(slug, action)
    return {"error": "Invalid action. Valid: info, logs, start, stop, restart, update"}


async def manage_updates(
    action: str = "list",
    entity_id: str | None = None,
    version: str | None = None,
    backup: bool = False,
    include_up_to_date: bool = False,
) -> dict[str, Any]:
    """
    See what can be updated (Home Assistant, the OS, add-ons, device firmware, HACS) and
    install it.

    Args:
        action: One of:
            - "list": Pending updates with installed and latest versions
            - "install": Install an update (entity_id; optional version, backup)
            - "skip": Skip the pending version (entity_id)
            - "clear_skipped": Stop skipping a version (entity_id)
        entity_id: The update entity, e.g. "update.home_assistant_core_update".
        version: For "install": a specific version, when the entity supports it.
        backup: For "install": make a backup first, when the entity supports it.
        include_up_to_date: For "list": also return what is already up to date.

    Note:
        Installing a Home Assistant Core or OS update restarts Home Assistant.
    """
    if action == "list":
        return await updates.list_updates(include_up_to_date)
    if action not in ("install", "skip", "clear_skipped"):
        return {"error": "Invalid action. Valid: list, install, skip, clear_skipped"}
    if not entity_id:
        return {"error": "entity_id is required"}
    if action == "install":
        return await updates.install_update(entity_id, version, backup)
    return await updates.skip_update(entity_id, clear=action == "clear_skipped")


async def manage_todo(
    action: str,
    entity_id: str | None = None,
    item: str | None = None,
    rename: str | None = None,
    status: str | None = None,
    description: str | None = None,
    due_date: str | None = None,
    due_datetime: str | None = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """
    Read and change to-do lists (shopping list, Todoist, local to-do...).

    Args:
        action: One of:
            - "lists": The to-do lists
            - "items": The items of a list (entity_id; optional status)
            - "add": Add an item (entity_id, item; optional description, due_date,
              due_datetime)
            - "update": Rename an item or change its status or details (entity_id, item;
              rename, status, description, due_date, due_datetime)
            - "remove": Remove an item (entity_id, item)
        entity_id: The to-do list, e.g. "todo.shopping_list".
        item: The item's name or uid.
        rename: For "update": the new name.
        status: "needs_action" or "completed". Filters "items", sets it for "update".
        description: Free text attached to the item.
        due_date: Due date, "YYYY-MM-DD".
        due_datetime: Due date and time, "YYYY-MM-DD HH:MM:SS".

    Examples:
        action="items", entity_id="todo.shopping_list", status="needs_action"
        action="add", entity_id="todo.shopping_list", item="Milk"
        action="update", entity_id="todo.shopping_list", item="Milk", status="completed"
    """
    if action == "lists":
        return await todo.list_todo_lists()
    if action not in ("items", "add", "update", "remove"):
        return {"error": "Invalid action. Valid: lists, items, add, update, remove"}
    if not entity_id:
        return {"error": "entity_id is required"}
    if action == "items":
        return await todo.get_todo_items(entity_id, status)
    if not item:
        return {"error": "item is required"}
    if action == "add":
        return await todo.add_todo_item(entity_id, item, description, due_date, due_datetime)
    if action == "update":
        return await todo.update_todo_item(
            entity_id, item, rename, status, description, due_date, due_datetime
        )
    return await todo.remove_todo_item(entity_id, item)


async def manage_hacs(
    action: str = "list",
    repository_id: str | None = None,
    category: str | None = None,
    search_query: str | None = None,
    installed_only: bool = True,
    version: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """
    Work with HACS, the community store (only when HACS is installed).

    Args:
        action: One of:
            - "info": State of HACS
            - "list": Repositories; installed ones by default, those with a pending
              upgrade first
            - "repository": Details of one repository (repository_id)
            - "download": Install or update a repository (repository_id; optional
              version). An integration needs a restart afterwards.
            - "add_repository": Add a custom repository (repository_id = "owner/name"
              on GitHub; category)
            - "remove_repository": Remove a repository and what it installed
              (repository_id)
        repository_id: The numeric ID of the repository, from "list"; "owner/name" for
            "add_repository".
        category: For "list": "integration", "plugin", "theme", "template",
            "appdaemon" or "python_script".
        search_query: For "list": text searched in names and descriptions.
        installed_only: For "list": False searches the whole store.
        version: For "download": a specific version.
        limit: For "list": maximum number of repositories (default 50).
    """
    if action == "info":
        return await hacs.get_hacs_info()
    if action == "list":
        return await hacs.list_repositories(category, installed_only, search_query, limit)
    if action not in ("repository", "download", "add_repository", "remove_repository"):
        return {
            "error": "Invalid action. Valid: info, list, repository, download, "
            "add_repository, remove_repository"
        }
    if not repository_id:
        return {"error": "repository_id is required"}
    if action == "add_repository":
        if not category:
            return {"error": "category is required to add a repository"}
        return await hacs.add_repository(repository_id, category)
    if action == "repository":
        return await hacs.get_repository(repository_id)
    if action == "remove_repository":
        return await hacs.remove_repository(repository_id)
    return await hacs.download_repository(repository_id, version)


async def get_camera_snapshot(entity_id: str) -> Image:
    """
    Get the current image of a camera, to look at what it sees. Use
    list_items(item_type="camera") to find the cameras.

    Args:
        entity_id: The camera entity, e.g. "camera.front_door".

    Returns:
        The image.
    """
    data, image_format = await camera.get_snapshot(entity_id)
    return Image(data=data, format=image_format)


async def get_radio_info(radio: str | None = None, include_devices: bool = False) -> dict[str, Any]:
    """
    Get the state of the radio networks: Zigbee (ZHA), Z-Wave JS and Thread. Use it to
    diagnose devices that drop off or respond slowly.

    Args:
        radio: "zha", "zwave_js" or "thread". Every configured network when omitted.
        include_devices: Also list each Zigbee device (link quality, last seen,
            availability) or Z-Wave node. Can be long.

    Returns:
        Per network: its settings (channel, PAN ID for Zigbee; controller and driver
        versions for Z-Wave), the number of devices and which are unavailable or dead.
    """
    return await radios.get_radio_info(radio, include_devices)


async def set_log_level(logger_name: str, level: str) -> dict[str, Any]:
    """
    Set the log level of an integration or a logger until the next restart, for example
    to debug an integration. Read the current levels with
    get_system_info(info_type="log_levels") and the log with get_system_data.

    Args:
        logger_name: An integration ("mqtt") or a logger name
            ("homeassistant.components.mqtt", "custom_components.foo").
        level: "debug", "info", "warning", "error", "critical" or "notset".
    """
    return await log_levels.set_log_level(logger_name, level)
