"""Automation and script traces (WebSocket API).

A trace is the step-by-step record of one run: what triggered it, which conditions
passed, which actions ran and where it stopped. Home Assistant keeps the last few runs
of each automation and script.
"""

import logging
from typing import Any

from app.api.entities import get_entity_state
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

TRACE_DOMAINS = ("automation", "script")
_MAX_TEXT = 300


async def resolve_item_id(domain: str, item_id: str) -> str:
    """Return the ID traces are stored under.

    Script traces use the script's object ID. Automation traces use the automation's
    configuration ``id``, which differs from its entity ID; it is read from the entity.
    """
    object_id = item_id.removeprefix(f"{domain}.")
    if domain != "automation":
        return object_id
    state = await get_entity_state(f"automation.{object_id}", lean=False)
    if isinstance(state, dict) and "error" not in state:
        config_id = state.get("attributes", {}).get("id")
        if config_id:
            return str(config_id)
    return object_id


def _short(value: Any) -> Any:
    """Shorten long text so a trace stays readable."""
    if isinstance(value, str) and len(value) > _MAX_TEXT:
        return value[:_MAX_TEXT] + "…"
    return value


def _summary(trace: dict[str, Any]) -> dict[str, Any]:
    """Keep the fields that tell what a run did."""
    timestamp = trace.get("timestamp") or {}
    summary = {
        "run_id": trace.get("run_id"),
        "start": timestamp.get("start"),
        "finish": timestamp.get("finish"),
        "state": trace.get("state"),
        "script_execution": trace.get("script_execution"),
        "trigger": trace.get("trigger"),
        "last_step": trace.get("last_step"),
        "error": _short(trace.get("error")),
    }
    return {key: value for key, value in summary.items() if value is not None}


@handle_api_errors
async def list_traces(item_id: str, domain: str = "automation", limit: int = 10) -> dict[str, Any]:
    """
    List the recent runs of an automation or a script.

    Args:
        item_id: The automation or script, as an entity ID or object ID.
        domain: "automation" or "script".
        limit: Maximum number of runs returned, most recent first.

    Returns:
        Dictionary with the runs: run_id, start, finish, state, script_execution
        ("finished", "failed_conditions", "error", "aborted"...), trigger, last_step
        and error.
    """
    if domain not in TRACE_DOMAINS:
        return {"error": f"Invalid domain '{domain}'. Valid: {', '.join(TRACE_DOMAINS)}."}
    trace_id = await resolve_item_id(domain, item_id)
    traces = await ws_command("trace/list", domain=domain, item_id=trace_id) or []
    runs = [_summary(trace) for trace in reversed(traces)][: max(int(limit), 1)]
    result: dict[str, Any] = {
        "domain": domain,
        "item_id": trace_id,
        "count": len(runs),
        "runs": runs,
    }
    if not runs:
        result["note"] = (
            "No trace stored. Home Assistant keeps the last runs only (5 by default), and "
            "none for automations and scripts defined without an id."
        )
    return result


@handle_api_errors
async def get_trace(item_id: str, run_id: str, domain: str = "automation") -> dict[str, Any]:
    """
    Get the step-by-step trace of one run.

    Args:
        item_id: The automation or script, as an entity ID or object ID.
        run_id: The run ID from list_traces.
        domain: "automation" or "script".

    Returns:
        The run summary plus its steps: for each path (trigger/0, condition/0,
        action/1...), the result, any error and the variables it changed.
    """
    if domain not in TRACE_DOMAINS:
        return {"error": f"Invalid domain '{domain}'. Valid: {', '.join(TRACE_DOMAINS)}."}
    trace_id = await resolve_item_id(domain, item_id)
    trace = await ws_command("trace/get", domain=domain, item_id=trace_id, run_id=run_id) or {}

    steps = []
    for path, entries in (trace.get("trace") or {}).items():
        for entry in entries:
            step: dict[str, Any] = {"path": path, "timestamp": entry.get("timestamp")}
            if entry.get("result") is not None:
                step["result"] = entry["result"]
            if entry.get("error"):
                step["error"] = _short(entry["error"])
            changed = entry.get("changed_variables")
            if changed:
                step["changed_variables"] = sorted(changed)
            steps.append(step)
    steps.sort(key=lambda step: step.get("timestamp") or "")

    return {
        "domain": domain,
        "item_id": trace_id,
        **_summary(trace),
        "steps": steps,
    }
