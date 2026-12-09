"""Trace MCP tool: why an automation or a script did, or did not, do something."""

import logging
from typing import Any

from app.api import traces

logger = logging.getLogger(__name__)


async def get_traces(
    item_id: str,
    domain: str = "automation",
    run_id: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """
    Get the execution traces of an automation or a script: the recent runs, or the
    step-by-step detail of one run. Use it to find out why an automation did not fire,
    stopped on a condition or failed.

    Args:
        item_id: The automation or script, e.g. "automation.morning_lights" or
            "morning_lights".
        domain: "automation" (default) or "script".
        run_id: A run ID from the list. When given, returns that run's steps.
        limit: Maximum number of runs listed, most recent first (default: 10).

    Returns:
        Without run_id: the runs, each with run_id, start, finish, script_execution
        ("finished", "failed_conditions", "error", "aborted"...), trigger and error.
        With run_id: the same summary plus "steps": for each path (trigger/0,
        condition/0, action/1...), its result, error and changed variables.

    Examples:
        item_id="automation.morning_lights" - the last runs
        item_id="automation.morning_lights", run_id="a1b2..." - what one run did
        item_id="script.good_night", domain="script"

    Note:
        Home Assistant keeps only the last runs (5 by default).
    """
    if run_id:
        return await traces.get_trace(item_id, run_id, domain)
    return await traces.list_traces(item_id, domain, limit)
