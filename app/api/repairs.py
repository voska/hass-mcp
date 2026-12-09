"""Repairs and system log API module for hass-mcp."""

import logging
from datetime import UTC, datetime
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@handle_api_errors
async def list_repairs(include_ignored: bool = False) -> dict[str, Any]:
    """List the repair issues Home Assistant reports.

    Args:
        include_ignored: Also return the issues the user chose to ignore.
    """
    result = await ws_command("repairs/list_issues")
    issues = [
        issue
        for issue in (result or {}).get("issues", [])
        if include_ignored or not issue.get("ignored")
    ]
    return {"count": len(issues), "issues": issues}


def _iso(timestamp: Any) -> str | None:
    if not isinstance(timestamp, (int, float)):
        return None
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")


@handle_api_errors
async def get_system_log(
    level: str | None = None,
    integration: str | None = None,
    search_term: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Get the errors and warnings Home Assistant logged since it started.

    Args:
        level: Minimum-exact level filter: "ERROR", "WARNING"...
        integration: Keep the entries whose logger name mentions this integration.
        search_term: Keep the entries whose message or logger mentions this text.
        limit: Maximum number of entries, most recent first (default 50).
    """
    entries = await ws_command("system_log/list") or []
    result = []
    for entry in entries:
        message = "\n".join(str(m) for m in entry.get("message") or [])
        name = str(entry.get("name", ""))
        if level and str(entry.get("level", "")).upper() != level.upper():
            continue
        if integration and integration.lower() not in name.lower():
            continue
        if search_term and search_term.lower() not in f"{name} {message}".lower():
            continue
        source = entry.get("source") or []
        result.append(
            {
                "level": entry.get("level"),
                "logger": name,
                "message": message,
                "count": entry.get("count"),
                "first_occurred": _iso(entry.get("first_occurred")),
                "last_occurred": _iso(entry.get("timestamp")),
                "source": ":".join(str(part) for part in source) if source else None,
                "exception": (entry.get("exception") or "")[-1500:] or None,
            }
        )
    result.sort(key=lambda e: e["last_occurred"] or "", reverse=True)
    counts: dict[str, int] = {}
    for item in result:
        counts[str(item["level"])] = counts.get(str(item["level"]), 0) + 1
    return {
        "total": len(result),
        "by_level": counts,
        "entries": result[: max(1, limit)],
    }
