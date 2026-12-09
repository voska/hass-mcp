"""Supervisor API module for hass-mcp: add-ons, host, operating system.

The Supervisor is reached through Home Assistant's ``supervisor/api`` WebSocket command.
It only exists on Home Assistant OS and Supervised installations.
"""

import logging
import re
from typing import Any

from app.config import HA_URL, get_ha_headers
from app.core import get_client
from app.core.decorators import handle_api_errors
from app.core.websocket import HassWebSocketError, ws_command

logger = logging.getLogger(__name__)

NOT_AVAILABLE = (
    "The Supervisor is not available: this needs Home Assistant OS or a Supervised install."
)
INFO_ENDPOINTS = {
    "supervisor": "/supervisor/info",
    "host": "/host/info",
    "core": "/core/info",
    "os": "/os/info",
    "resolution": "/resolution/info",
    "network": "/network/info",
}
ADDON_ACTIONS = ("start", "stop", "restart", "update")
_SLUG = re.compile(r"^[a-z0-9_-]+$")
_SECRET = re.compile(r"pass|secret|token|key|credential|auth", re.IGNORECASE)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
ADDON_LIST_FIELDS = (
    "slug",
    "name",
    "description",
    "state",
    "version",
    "version_latest",
    "update_available",
    "repository",
)


async def supervisor_request(
    endpoint: str, method: str = "get", data: dict[str, Any] | None = None, timeout: float = 30.0
) -> Any:
    """Send a request to the Supervisor.

    Raises:
        HassWebSocketError: If the Supervisor refuses or does not exist.
    """
    try:
        return await ws_command(
            "supervisor/api", timeout=timeout, endpoint=endpoint, method=method, data=data
        )
    except HassWebSocketError as e:
        if e.code == "unknown_command":
            raise HassWebSocketError(NOT_AVAILABLE, code="unknown_command") from e
        raise


def _redact(value: Any, key: str = "") -> Any:
    """Hide option values that look like credentials: they must not reach the model."""
    if isinstance(value, dict):
        return {k: _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item, key) for item in value]
    if _SECRET.search(key) and value not in (None, "", False, True):
        return "<redacted>"
    return value


def _check_slug(slug: str) -> str | None:
    """Return an error message unless the slug is a plain add-on slug."""
    if not slug or not _SLUG.match(slug):
        return f"Invalid add-on slug '{slug}'. List the add-ons to find it."
    return None


@handle_api_errors
async def list_addons(search_query: str | None = None) -> list[dict[str, Any]]:
    """List the installed add-ons with their state and version."""
    result = await supervisor_request("/addons")
    addons = [
        {field: addon.get(field) for field in ADDON_LIST_FIELDS}
        for addon in (result or {}).get("addons", [])
    ]
    if search_query:
        needle = search_query.lower()
        addons = [
            a for a in addons if needle in f"{a['slug']} {a['name']} {a['description']}".lower()
        ]
    return sorted(addons, key=lambda a: str(a["name"]).lower())


@handle_api_errors
async def get_addon_info(slug: str) -> dict[str, Any]:
    """Get the details of an installed add-on: state, version, options, ports, resources."""
    error = _check_slug(slug)
    if error:
        return {"error": error}
    info = await supervisor_request(f"/addons/{slug}/info")
    # Images are flags here, and the long description is rarely what was asked.
    for key in ("long_description", "icon", "logo", "translations", "schema"):
        info.pop(key, None)
    info["options"] = _redact(info.get("options"))
    return info


@handle_api_errors
async def get_addon_logs(slug: str, lines: int = 100) -> dict[str, Any]:
    """Get the last log lines of an add-on.

    Args:
        slug: The add-on slug, e.g. "core_mosquitto".
        lines: Number of lines returned from the end (default 100, at most 1000).
    """
    error = _check_slug(slug)
    if error:
        return {"error": error}
    client = await get_client()
    response = await client.get(
        f"{HA_URL}/api/hassio/addons/{slug}/logs",
        headers={**get_ha_headers(), "Accept": "text/plain"},
        timeout=30.0,
    )
    if response.status_code in (401, 403, 404):
        return {"error": f"Logs of add-on '{slug}' are not available ({response.status_code})."}
    response.raise_for_status()
    all_lines = _ANSI.sub("", response.text).splitlines()
    kept = all_lines[-max(1, min(lines, 1000)) :]
    return {"slug": slug, "total_lines": len(all_lines), "lines": len(kept), "log": "\n".join(kept)}


@handle_api_errors
async def get_supervisor_info(info_type: str) -> dict[str, Any]:
    """Get information from the Supervisor.

    Args:
        info_type: "supervisor", "host", "core", "os", "resolution" or "network".
    """
    if info_type not in INFO_ENDPOINTS:
        return {"error": f"Invalid info_type. Valid: {', '.join(INFO_ENDPOINTS)}"}
    return await supervisor_request(INFO_ENDPOINTS[info_type])


@handle_api_errors
async def addon_action(slug: str, action: str) -> dict[str, Any]:
    """Start, stop, restart or update an add-on."""
    error = _check_slug(slug)
    if error:
        return {"error": error}
    if action not in ADDON_ACTIONS:
        return {"error": f"Invalid action. Valid: {', '.join(ADDON_ACTIONS)}"}
    endpoint = f"/store/addons/{slug}/update" if action == "update" else f"/addons/{slug}/{action}"
    await supervisor_request(endpoint, method="post", timeout=300.0)
    return {"status": "ok", "slug": slug, "action": action}
