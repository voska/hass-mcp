"""HACS API module for hass-mcp.

HACS (Home Assistant Community Store) is a custom integration; these commands exist
only when it is installed.
"""

import logging
import re
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import HassWebSocketError, ws_command

logger = logging.getLogger(__name__)

_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
NOT_INSTALLED = "HACS is not installed on this Home Assistant."
CATEGORIES = ("integration", "plugin", "theme", "template", "appdaemon", "python_script")
LIST_FIELDS = (
    "id",
    "full_name",
    "name",
    "category",
    "installed",
    "installed_version",
    "available_version",
    "pending_upgrade",
    "description",
    "stars",
)


async def _hacs(command: str, **payload: Any) -> Any:
    try:
        return await ws_command(command, **payload)
    except HassWebSocketError as e:
        if e.code == "unknown_command":
            raise HassWebSocketError(NOT_INSTALLED, code="unknown_command") from e
        raise


@handle_api_errors
async def get_hacs_info() -> dict[str, Any]:
    """Get the state of HACS: version, stage, disabled reason, enabled categories."""
    return await _hacs("hacs/info")


@handle_api_errors
async def list_repositories(
    category: str | None = None,
    installed_only: bool = True,
    search_query: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """List HACS repositories.

    Args:
        category: "integration", "plugin", "theme"...
        installed_only: Only what is installed (default). False searches the whole store.
        search_query: Text searched in the name and the description.
        limit: Maximum number of repositories returned.
    """
    if category and category not in CATEGORIES:
        return {"error": f"category must be one of {', '.join(CATEGORIES)}"}
    repositories = await _hacs(
        "hacs/repositories/list", categories=[category] if category else None
    )
    result = []
    for repo in repositories or []:
        if installed_only and not repo.get("installed"):
            continue
        text = f"{repo.get('full_name')} {repo.get('name')} {repo.get('description')}".lower()
        if search_query and search_query.lower() not in text:
            continue
        result.append({field: repo.get(field) for field in LIST_FIELDS})
    result.sort(key=lambda r: (not r["pending_upgrade"], str(r["name"]).lower()))
    return {
        "total": len(result),
        "pending_upgrades": sum(1 for r in result if r["pending_upgrade"]),
        "repositories": result[: max(1, limit)],
    }


@handle_api_errors
async def get_repository(repository_id: str) -> dict[str, Any]:
    """Get the details of a HACS repository by its numeric ID."""
    return await _hacs("hacs/repository/info", repository_id=str(repository_id))


@handle_api_errors
async def download_repository(repository_id: str, version: str | None = None) -> dict[str, Any]:
    """Install or update a HACS repository. Integrations need a restart afterwards."""
    await _hacs("hacs/repository/download", repository=str(repository_id), version=version)
    return {"status": "downloaded", "repository_id": str(repository_id), "version": version}


@handle_api_errors
async def add_repository(repository: str, category: str) -> dict[str, Any]:
    """Add a custom repository to HACS.

    Args:
        repository: "owner/name" on GitHub, or its URL.
        category: "integration", "plugin", "theme"...
    """
    if category not in CATEGORIES:
        return {"error": f"category must be one of {', '.join(CATEGORIES)}"}
    name = repository.removeprefix("https://github.com/").removesuffix(".git").strip("/")
    if not _REPOSITORY.match(name):
        return {"error": "repository must be 'owner/name' on GitHub"}
    await _hacs("hacs/repositories/add", repository=name, category=category)
    return {"status": "added", "repository": name, "category": category}


@handle_api_errors
async def remove_repository(repository_id: str) -> dict[str, Any]:
    """Remove a repository from HACS, uninstalling what it installed."""
    await _hacs("hacs/repository/remove", repository=str(repository_id))
    return {"status": "removed", "repository_id": str(repository_id)}
