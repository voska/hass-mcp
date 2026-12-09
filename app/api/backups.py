"""Backups API module for hass-mcp.

Uses Home Assistant's own backup manager over the WebSocket API. It works on every
installation type, not only with the Supervisor.
"""

import logging
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)


def _summarize(backup: dict[str, Any]) -> dict[str, Any]:
    """Keep what identifies a backup; ``slug`` is kept as an alias of ``backup_id``."""
    agents = backup.get("agents") or {}
    sizes = [a.get("size") for a in agents.values() if isinstance(a, dict) and a.get("size")]
    return {
        "backup_id": backup.get("backup_id"),
        "slug": backup.get("backup_id"),
        "name": backup.get("name"),
        "date": backup.get("date"),
        "size": max(sizes) if sizes else None,
        "locations": sorted(agents),
        "protected": any(a.get("protected") for a in agents.values() if isinstance(a, dict)),
        "automatic": backup.get("with_automatic_settings"),
        "homeassistant_included": backup.get("homeassistant_included"),
        "homeassistant_version": backup.get("homeassistant_version"),
        "database_included": backup.get("database_included"),
        "addons": len(backup.get("addons") or []),
        "folders": backup.get("folders") or [],
        "failed_locations": backup.get("failed_agent_ids") or [],
    }


@handle_api_errors
async def list_backups() -> dict[str, Any]:
    """List the backups, most recent first, with the state of the backup manager.

    Returns:
        available, backups, state ("idle", "create_backup"...), and the times of the
        last and next automatic backups.
    """
    info = await ws_command("backup/info")
    backups = sorted(
        (_summarize(b) for b in (info or {}).get("backups", [])),
        key=lambda b: str(b["date"]),
        reverse=True,
    )
    return {
        "available": True,
        "count": len(backups),
        "backups": backups,
        "state": info.get("state"),
        "last_completed_automatic_backup": info.get("last_completed_automatic_backup"),
        "next_automatic_backup": info.get("next_automatic_backup"),
        "location_errors": info.get("agent_errors") or {},
    }


@handle_api_errors
async def get_backup(backup_id: str) -> dict[str, Any]:
    """Get the full details of a backup."""
    result = await ws_command("backup/details", backup_id=backup_id)
    backup = (result or {}).get("backup")
    if not backup:
        return {"error": f"Backup {backup_id} not found"}
    return backup


@handle_api_errors
async def create_backup(
    name: str | None = None, password: str | None = None, full: bool = True
) -> dict[str, Any]:
    """Start a backup.

    Without a name, the backup uses the automatic backup settings configured in Home
    Assistant (what is included, where it is stored, encryption).

    Args:
        name: Name of the backup. With a name, a full local backup is made.
        password: Password for a named backup.
        full: Kept for compatibility; a named backup is always complete.

    Returns:
        The job ID of the backup, which runs in the background.
    """
    if not name:
        result = await ws_command("backup/generate_with_automatic_settings", timeout=60.0)
        return {"status": "started", "settings": "automatic", **(result or {})}
    agents = await ws_command("backup/agents/info")
    agent_ids = [a["agent_id"] for a in (agents or {}).get("agents", [])]
    local = [a for a in agent_ids if a.endswith(".local")] or agent_ids[:1]
    if not local:
        return {"error": "No backup location is available"}
    result = await ws_command(
        "backup/generate",
        timeout=60.0,
        agent_ids=local,
        name=name,
        password=password,
        include_homeassistant=True,
        include_database=True,
        include_all_addons=True,
        include_folders=["media", "share", "ssl"],
    )
    return {"status": "started", "name": name, "locations": local, **(result or {})}


@handle_api_errors
async def restore_backup(
    backup_slug: str, password: str | None = None, full: bool = True
) -> dict[str, Any]:
    """Restore a backup. Home Assistant restarts and its current state is replaced.

    Args:
        backup_slug: The backup_id of the backup.
        password: Password of the backup, if it is protected.
        full: Kept for compatibility; the whole backup is restored.
    """
    result = await ws_command("backup/details", backup_id=backup_slug)
    backup = (result or {}).get("backup")
    if not backup:
        return {"error": f"Backup {backup_slug} not found"}
    agents = sorted(backup.get("agents") or {})
    if not agents:
        return {"error": f"Backup {backup_slug} is not stored in any reachable location"}
    agent_id = next((a for a in agents if a.endswith(".local")), agents[0])
    await ws_command(
        "backup/restore",
        timeout=120.0,
        backup_id=backup_slug,
        agent_id=agent_id,
        password=password,
        restore_homeassistant=bool(backup.get("homeassistant_included")),
        restore_database=bool(backup.get("database_included")),
    )
    return {"status": "restoring", "backup_id": backup_slug, "location": agent_id}


@handle_api_errors
async def delete_backup(backup_slug: str) -> dict[str, Any]:
    """Delete a backup from every location."""
    result = await ws_command("backup/delete", backup_id=backup_slug)
    errors = (result or {}).get("agent_errors") or {}
    if errors:
        return {"error": f"Backup not deleted everywhere: {errors}"}
    return {"status": "deleted", "backup_id": backup_slug}
