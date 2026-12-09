"""The server exposes the right tools in each mode (checked in a fresh process)."""

import json
import os
import subprocess
import sys

import pytest

SCRIPT = """
import asyncio, json, logging
logging.disable(logging.CRITICAL)
import app.server as server
tools = asyncio.run(server.mcp.list_tools())
print(json.dumps({"tools": sorted(t.name for t in tools), "summary": server.get_registry_summary()}))
"""

WRITE_TOOLS = {
    "call_service_simple_tool",
    "call_service_tool",
    "create_automation_from_blueprint_tool",
    "create_calendar_event_tool",
    "delete_calendar_event_tool",
    "entity_action",
    "import_blueprint_tool",
    "manage_dashboard",
    "manage_item",
    "reload_integration_tool",
    "restart_ha",
    "restore_backup_tool",
    "run_script_tool",
    "set_log_level",
    "update_calendar_event_tool",
    "update_helper_tool",
}


def _server_tools(read_only: str) -> dict:
    env = {**os.environ, "HASS_MCP_READ_ONLY": read_only, "HA_TOKEN": "x"}
    output = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT], env=env, capture_output=True, text=True, check=True
    )
    return json.loads(output.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def normal():
    return _server_tools("false")


@pytest.fixture(scope="module")
def read_only():
    return _server_tools("true")


def test_normal_mode_exposes_every_tool(normal):
    assert set(normal["tools"]) >= WRITE_TOOLS
    assert normal["summary"]["read_only"] is False
    assert normal["summary"]["tools_hidden"] == []
    assert {"get_history", "get_metrics", "get_server_mode"} <= set(normal["tools"])


def test_read_only_mode_hides_every_write_tool(normal, read_only):
    exposed = set(read_only["tools"])
    assert exposed.isdisjoint(WRITE_TOOLS)
    assert set(read_only["summary"]["tools_hidden"]) == WRITE_TOOLS
    assert exposed == set(normal["tools"]) - WRITE_TOOLS
    assert read_only["summary"]["read_only"] is True
    assert read_only["summary"]["restricted_actions"] == {
        "manage_addon": {"action": ["restart", "start", "stop", "update"]},
        "manage_events": {"action": ["fire"]},
        "manage_hacs": {"action": ["add_repository", "download", "remove_repository"]},
        "manage_notifications": {"action": ["send", "test"]},
        "manage_todo": {"action": ["add", "remove", "update"]},
        "manage_updates": {"action": ["clear_skipped", "install", "skip"]},
        "manage_webhooks": {"action": ["test"]},
    }


def test_every_tool_is_classified(normal):
    """A tool registered outside the registry would escape read-only mode."""
    assert set(normal["tools"]) == set(normal["summary"]["tools_exposed"])
