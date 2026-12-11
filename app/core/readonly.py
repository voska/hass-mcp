"""Read-only mode for hass-mcp.

With ``HASS_MCP_READ_ONLY=true`` the server must not be able to change Home Assistant.
This is enforced twice:

1. Tools that only write are not registered, and tools that mix reads and writes
   refuse their write actions (see ``app.server``).
2. Every outgoing call is checked here, at the transport level. This is the guarantee:
   even a tool that was classified wrongly cannot send a write.

The transport check is an allowlist. Anything that is not known to be a read is refused.
"""

import re
from typing import Any
from urllib.parse import urlsplit

from app import config


class ReadOnlyError(Exception):
    """Raised when a write is attempted while read-only mode is on."""


READ_ONLY_MESSAGE = (
    "Read-only mode is enabled (HASS_MCP_READ_ONLY=true): this operation would change "
    "Home Assistant and was not sent."
)

# HTTP methods that never change state.
_SAFE_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# POST endpoints that only compute or read.
_SAFE_POST_PATHS = frozenset(
    {
        "/api/template",
        "/api/config/core/check_config",
    }
)

# Services that only return data, callable through POST /api/services/<domain>/<service>.
_SAFE_SERVICES = frozenset(
    {
        "calendar/get_events",
        "todo/get_items",
        "weather/get_forecasts",
    }
)

# WebSocket commands that only read.
_SAFE_WS_COMMANDS = frozenset(
    {
        "auth",
        "ping",
        "get_states",
        "get_config",
        "get_services",
        "get_panels",
        "render_template",
        "validate_config",
        "search/related",
        "recorder/statistics_during_period",
        "recorder/list_statistic_ids",
        "recorder/get_statistics_metadata",
        "recorder/info",
        "history/history_during_period",
        "logbook/get_events",
        "lovelace/config",
        "lovelace/resources",
        "lovelace/dashboards/list",
        "energy/get_prefs",
        "energy/info",
        "energy/validate",
        "repairs/list_issues",
        "system_health/info",
        "manifest/list",
        "manifest/get",
        "config_entries/get",
        "config_entries/subentries/list",
        "config/entity_registry/list",
        "config/entity_registry/list_for_display",
        "config/entity_registry/get",
        "config/entity_registry/get_entries",
        "config/device_registry/list",
        "config/area_registry/list",
        "config/floor_registry/list",
        "config/label_registry/list",
        "config/category_registry/list",
        "blueprint/list",
        "trace/list",
        "trace/get",
        "trace/contexts",
        "todo/item/list",
        "calendar/event/list",
        "hacs/info",
        "hacs/repositories/list",
        "hacs/repository/info",
        "backup/info",
        "backup/details",
        "backup/agents/info",
        "system_log/list",
        "logger/log_info",
        "zha/devices",
        "zha/groups",
        "zha/network/settings",
        "zwave_js/network_status",
        "thread/list_datasets",
        "otbr/info",
        "tag/list",
        "zone/list",
        "person/list",
        "frontend/get_themes",
        "assist_pipeline/pipeline/list",
        "assist_pipeline/pipeline/get",
        "automation/config",
        "script/config",
        "scene/config",
    }
)

# Helper collections expose "<domain>/list". They are named one by one: a pattern such
# as "<anything>/list" would also allow application_credentials/list or auth/list.
_SAFE_WS_COMMANDS |= frozenset(
    f"{domain}/list"
    for domain in (
        "input_boolean",
        "input_number",
        "input_text",
        "input_select",
        "input_datetime",
        "input_button",
        "counter",
        "timer",
        "schedule",
    )
)

# Supervisor endpoints that only read and whose answers this server filters.
_SAFE_SUPERVISOR_ENDPOINT = re.compile(
    r"^/(?:addons|addons/[a-z0-9_-]+/info|(?:supervisor|host|os|core|network|resolution)/info)$"
)


def is_read_only() -> bool:
    """Return True when read-only mode is on."""
    return bool(config.READ_ONLY)


def is_safe_http_request(method: str, url: str) -> bool:
    """Return True when an HTTP request cannot change Home Assistant.

    Args:
        method: HTTP method.
        url: Full request URL.
    """
    if method.upper() in _SAFE_HTTP_METHODS:
        return True
    if method.upper() != "POST":
        return False
    path = urlsplit(url).path.rstrip("/")
    if path in _SAFE_POST_PATHS:
        return True
    prefix = "/api/services/"
    return path.startswith(prefix) and path[len(prefix) :] in _SAFE_SERVICES


def is_safe_ws_command(message: dict[str, Any]) -> bool:
    """Return True when a WebSocket command cannot change Home Assistant.

    Args:
        message: The command about to be sent, with its ``type``.
    """
    command = str(message.get("type", ""))
    if command == "supervisor/api":
        return str(message.get("method", "get")).lower() == "get" and bool(
            _SAFE_SUPERVISOR_ENDPOINT.match(str(message.get("endpoint", "")))
        )
    if command == "call_service":
        service = f"{message.get('domain')}/{message.get('service')}"
        return service in _SAFE_SERVICES
    return command in _SAFE_WS_COMMANDS


def check_http_request(method: str, url: str) -> None:
    """Refuse an HTTP write while read-only mode is on.

    Raises:
        ReadOnlyError: If the request would change Home Assistant.
    """
    if is_read_only() and not is_safe_http_request(method, url):
        raise ReadOnlyError(f"{READ_ONLY_MESSAGE} ({method.upper()} {urlsplit(url).path})")


def check_ws_command(message: dict[str, Any]) -> None:
    """Refuse a WebSocket write while read-only mode is on.

    Raises:
        ReadOnlyError: If the command would change Home Assistant.
    """
    if is_read_only() and not is_safe_ws_command(message):
        raise ReadOnlyError(f"{READ_ONLY_MESSAGE} (WebSocket {message.get('type')})")
