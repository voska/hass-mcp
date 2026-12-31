"""
MCP protocol-level tests for hass-mcp.

Drives the server through the real MCP protocol (initialize, list_tools,
call_tool, list_prompts, get_prompt) over an in-memory transport, with the
Home Assistant HTTP backend mocked by respx. Complements tests/test_server.py,
which calls tool functions as plain Python and never crosses the protocol
boundary — that surface misses bugs in tool output serialization and prompt
message validation.

Uses pytest-anyio rather than pytest-asyncio: the MCP SDK's in-memory transport
runs inside an anyio task group, which conflicts with pytest-asyncio's task
boundary across fixture setup and test body.
"""

from typing import Any, Dict
from unittest.mock import AsyncMock

import pytest
import respx
import httpx
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import AnyUrl

from app.server import mcp


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


# tests/conftest.py installs an autouse fixture that replaces httpx.AsyncClient
# with a MagicMock. That prevents respx from intercepting at the transport
# layer. Override here so the real httpx runs and respx can mock it.
@pytest.fixture(autouse=True)
def mock_get_client():
    yield


@pytest.fixture(autouse=True)
def reset_area_cache():
    """Area cache is a module-level singleton; force a fresh fetch each test
    so respx mocks of /api/template are honored."""
    from app.areas import invalidate_cache
    invalidate_cache()
    yield
    invalidate_cache()


# --- Sanity tests (expected to pass on master) ------------------------------

async def test_initialize_handshake():
    """The server completes the MCP initialize handshake."""
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.send_ping()
        assert result is not None


EXPECTED_TOOLS = {
    "call_service_tool",
    "domain_summary_tool",
    "entity_action",
    "get_entities_by_area",
    "get_entity",
    "get_error_log",
    "get_history",
    "get_history_range",
    "get_statistics",
    "get_statistics_range",
    "get_version",
    "list_automations",
    "get_automation_config",
    "get_script_config",
    "list_automation_traces",
    "get_automation_trace",
    "list_entities",
    "render_template",
    "restart_ha",
    "search_entities_tool",
    "system_overview",
    # Dashboard (Lovelace) editing
    "list_dashboards",
    "get_dashboard_config",
    "set_dashboard_config",
    "add_card",
    "update_card",
    "remove_card",
    "move_card",
    "add_view",
    "remove_view",
    "update_view",
    "list_view_sections",
    "list_dashboard_backups",
    "restore_dashboard",
}


async def test_list_tools_returns_expected_set():
    """The set of registered tools matches what the server advertises."""
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.list_tools()
        got = {t.name for t in result.tools}
        assert got == EXPECTED_TOOLS, f"Tool surface drift: {got ^ EXPECTED_TOOLS}"


EXPECTED_PROMPTS = {
    "automation_health_check",
    "create_automation",
    "dashboard_layout_generator",
    "debug_automation",
    "entity_naming_consistency",
    "routine_optimizer",
    "troubleshoot_entity",
}


async def test_list_prompts_returns_expected_set():
    """The set of registered prompts matches what the server advertises."""
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.list_prompts()
        got = {p.name for p in result.prompts}
        assert got == EXPECTED_PROMPTS, f"Prompt surface drift: {got ^ EXPECTED_PROMPTS}"


# --- Bug detectors (currently fail on master) -------------------------------

# Minimal arguments needed to invoke each prompt.
PROMPT_ARGS = {
    "create_automation": {"trigger_type": "state"},
    "debug_automation": {"automation_id": "automation.test"},
    "troubleshoot_entity": {"entity_id": "light.test"},
    "routine_optimizer": {},
    "automation_health_check": {},
    "entity_naming_consistency": {},
    "dashboard_layout_generator": {},
}


async def test_all_prompts_use_valid_roles():
    """Every prompt message must have role in {user, assistant} per MCP spec."""
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        prompts = await client.list_prompts()
        bad = []
        for p in prompts.prompts:
            args = PROMPT_ARGS.get(p.name, {})
            result = await client.get_prompt(p.name, arguments=args)
            for i, msg in enumerate(result.messages):
                if msg.role not in ("user", "assistant"):
                    bad.append(f"{p.name}.messages[{i}].role={msg.role!r}")
        assert not bad, "Invalid prompt roles: " + "; ".join(bad)


@respx.mock
async def test_call_service_tool_returns_dict_for_empty_list():
    """call_service_tool must yield a dict even when HA returns [] (e.g. automation.reload).

    The tool is annotated `Dict[str, Any]` and MCP SDKs that enforce return-type
    validation reject list payloads. The serialized result must parse to a dict.
    """
    import json

    respx.post("http://localhost:8123/api/services/automation/reload").mock(
        return_value=httpx.Response(200, json=[])
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "call_service_tool",
            arguments={"domain": "automation", "service": "reload"},
        )
        assert not result.isError, f"call_service_tool errored: {result.content}"
        payload = json.loads(result.content[0].text)
        assert isinstance(payload, dict), (
            f"call_service_tool returned {type(payload).__name__}, expected dict. "
            f"This breaks MCP output validation on SDKs that enforce the return "
            f"type annotation. Got: {payload!r}"
        )
        assert payload["success"] is True
        assert payload["affected_entities"] == []


# --- Roundtrip with respx (expected to pass on master) ----------------------

@respx.mock
async def test_render_template_via_protocol():
    arguments = {"template": "{{ x * 2 }}", "variables": {"x": 21}}
    respx.post("http://localhost:8123/api/template", json=arguments).mock(
        return_value=httpx.Response(200, text="42")
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("render_template", arguments=arguments)
        assert not result.isError
        assert result.content[0].text == "42"


@respx.mock
async def test_call_service_tool_reports_http_failure():
    import json

    respx.post("http://localhost:8123/api/services/light/turn_on").mock(
        return_value=httpx.Response(400)
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "call_service_tool", arguments={"domain": "light", "service": "turn_on"}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        error = "HTTP error: 400 - Bad Request"
        assert payload["success"] is False
        assert payload["error"] == error
        assert payload["affected_entities"] == {"error": error}


@pytest.mark.parametrize("status, body, success, error", [
    pytest.param(200, [], True, None, id="empty-list"),
    pytest.param(400, None, False, "HTTP error: 400 - Bad Request", id="http-failure"),
])
@respx.mock
async def test_restart_ha_via_protocol(status, body, success, error):
    import json

    restart = respx.post("http://localhost:8123/api/services/homeassistant/restart").mock(
        return_value=httpx.Response(status, json=body)
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("restart_ha", arguments={})
        assert restart.call_count == 1
        assert not result.isError, result.content
        payload = json.loads(result.content[0].text)
        assert payload["success"] is success
        assert payload.get("error") == error


@pytest.mark.parametrize("suffix", ["", "/detailed"], ids=["standard", "detailed"])
@respx.mock
async def test_read_entity_resource_renders_state(suffix):
    respx.get("http://localhost:8123/api/states/light.kitchen").mock(
        return_value=httpx.Response(
            200, json={"entity_id": "light.kitchen", "state": "on", "attributes": {}}
        )
    )
    respx.post("http://localhost:8123/api/template").mock(
        return_value=httpx.Response(200, text="light.kitchen\x1fKitchen")
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.read_resource(AnyUrl(f"hass://entities/light.kitchen{suffix}"))
        text = result.contents[0].text
        assert "**State**: on\n" in text
        assert "Error retrieving entity" not in text


@respx.mock
async def test_get_entity_via_protocol():
    """End-to-end: MCP protocol -> tool -> mocked HA -> response surfaces in tool output."""
    respx.get("http://localhost:8123/api/states/light.kitchen").mock(
        return_value=httpx.Response(
            200,
            json={
                "entity_id": "light.kitchen",
                "state": "on",
                "attributes": {"brightness": 255},
                "last_changed": "2026-01-01T00:00:00+00:00",
                "last_updated": "2026-01-01T00:00:00+00:00",
            },
        )
    )
    respx.post("http://localhost:8123/api/template").mock(
        return_value=httpx.Response(200, text="light.kitchen\x1fKitchen")
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_entity", arguments={"entity_id": "light.kitchen"}
        )
        assert not result.isError
        text = result.content[0].text
        assert "on" in text
        assert "Kitchen" in text, "area should be surfaced in the lean response"


# --- area resolution -------------------------------------------------------

@respx.mock
async def test_get_entity_includes_area_from_template():
    """Single-entity area lookup hits /api/template; area surfaces in output."""
    respx.get("http://localhost:8123/api/states/light.living_room").mock(
        return_value=httpx.Response(200, json={
            "entity_id": "light.living_room",
            "state": "on",
            "attributes": {"friendly_name": "Living Room Lamp"},
            "last_changed": "2026-01-01T00:00:00+00:00",
            "last_updated": "2026-01-01T00:00:00+00:00",
        })
    )
    respx.post("http://localhost:8123/api/template").mock(
        return_value=httpx.Response(
            200, text="light.living_room\x1fLiving Room\nlight.kitchen\x1fKitchen"
        )
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_entity", arguments={"entity_id": "light.living_room"}
        )
        assert not result.isError
        assert "Living Room" in result.content[0].text


@respx.mock
async def test_entity_without_area_returns_null_not_unknown():
    """Entities with no area assigned must surface as None, not 'Unknown' —
    Issue #28 was caused by the previous 'Unknown' fallback misleading the LLM."""
    import json

    respx.get("http://localhost:8123/api/states/sensor.backup_state").mock(
        return_value=httpx.Response(200, json={
            "entity_id": "sensor.backup_state",
            "state": "idle",
            "attributes": {},
            "last_changed": "2026-01-01T00:00:00+00:00",
            "last_updated": "2026-01-01T00:00:00+00:00",
        })
    )
    # Template returns the entity with empty area (the canonical "no area" shape).
    respx.post("http://localhost:8123/api/template").mock(
        return_value=httpx.Response(200, text="sensor.backup_state\x1f")
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_entity",
            arguments={"entity_id": "sensor.backup_state", "detailed": True},
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["area"] is None, f"area should be null, got {payload['area']!r}"


@respx.mock
async def test_get_entities_by_area_filters_correctly():
    """get_entities_by_area must return only entities in the named area,
    case-insensitively, and pass through additional domain filtering."""
    import json

    respx.get("http://localhost:8123/api/states").mock(
        return_value=httpx.Response(200, json=[
            {"entity_id": "light.kitchen", "state": "on", "attributes": {}},
            {"entity_id": "light.bedroom", "state": "off", "attributes": {}},
            {"entity_id": "sensor.kitchen_temp", "state": "20", "attributes": {}},
        ])
    )
    respx.post("http://localhost:8123/api/template").mock(
        return_value=httpx.Response(200, text=(
            "light.kitchen\x1fKitchen\n"
            "light.bedroom\x1fBedroom\n"
            "sensor.kitchen_temp\x1fKitchen"
        ))
    )

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        # Case-insensitive area match, no domain filter.
        result = await client.call_tool("get_entities_by_area", {"area": "kitchen"})
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["count"] == 2
        ids = {e["entity_id"] for e in payload["entities"]}
        assert ids == {"light.kitchen", "sensor.kitchen_temp"}
        assert payload["area"] == "Kitchen"  # canonicalized from the matched entities


@respx.mock
async def test_get_entities_by_area_reports_ha_errors():
    """An HA failure must reach the caller instead of crashing the tool."""
    import json

    respx.get("http://localhost:8123/api/states").mock(
        return_value=httpx.Response(401)
    )

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("get_entities_by_area", {"area": "Kitchen"})
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["error"] == "HTTP error: 401 - Unauthorized"
        assert payload["count"] == 0
        assert payload["entities"] == []


@pytest.mark.parametrize("tool", ["list_entities", "list_automations"])
@pytest.mark.parametrize("failure, message", [
    ({"return_value": httpx.Response(401)}, "HTTP error: 401 - Unauthorized"),
    (
        {"side_effect": httpx.ConnectError("refused")},
        "Connection error: Cannot connect to Home Assistant at http://localhost:8123",
    ),
])
@respx.mock
async def test_list_tools_report_ha_errors(tool, failure, message):
    """An HA failure must reach the caller in full, not inside a validation error."""
    respx.get("http://localhost:8123/api/states").mock(**failure)

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(tool, {})
        assert result.isError
        assert result.content[0].text == f"Error executing tool {tool}: {message}"


@respx.mock
async def test_area_cache_handles_template_failure_gracefully():
    """If /api/template fails, area lookups return None but the tool still
    succeeds — area is a best-effort enrichment, not a hard requirement."""
    import json

    respx.get("http://localhost:8123/api/states/light.kitchen").mock(
        return_value=httpx.Response(200, json={
            "entity_id": "light.kitchen",
            "state": "on",
            "attributes": {},
            "last_changed": "2026-01-01T00:00:00+00:00",
            "last_updated": "2026-01-01T00:00:00+00:00",
        })
    )
    respx.post("http://localhost:8123/api/template").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_entity",
            arguments={"entity_id": "light.kitchen", "detailed": True},
        )
        assert not result.isError, "tool must not fail when area enrichment fails"
        payload = json.loads(result.content[0].text)
        assert payload["area"] is None


@respx.mock
async def test_get_error_log_uses_hassio_endpoint_on_ha_os():
    """HA OS / Supervised exposes Core logs at /api/hassio/core/logs; the
    standalone /api/error_log endpoint returns 404 there. get_error_log must
    try the hassio endpoint first."""
    import json

    respx.get("http://localhost:8123/api/hassio/core/logs").mock(
        return_value=httpx.Response(
            200,
            text="2026-05-16 12:00:00 ERROR (MainThread) [mqtt] connection lost\n"
                 "2026-05-16 12:00:01 WARNING (MainThread) [zwave] retrying\n",
        )
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("get_error_log", arguments={})
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["error_count"] == 1
        assert payload["warning_count"] == 1
        assert payload["integration_mentions"]["mqtt"] == 1
        assert payload["integration_mentions"]["zwave"] == 1


@respx.mock
async def test_get_error_log_uses_shared_tls_context(monkeypatch):
    import json
    import ssl
    from unittest.mock import patch

    context = ssl.create_default_context()
    monkeypatch.setattr("app.hass._build_ssl_context", lambda: context)
    hassio = respx.get("http://localhost:8123/api/hassio/core/logs").respond(404)
    standalone = respx.get("http://localhost:8123/api/error_log").respond(
        200, text="ERROR [mqtt] connection lost\n"
    )

    with patch("app.hass.httpx.AsyncClient", wraps=httpx.AsyncClient) as constructor:
        async with create_connected_server_and_client_session(
            mcp._mcp_server, raise_exceptions=True
        ) as client:
            result = await client.call_tool("get_error_log", arguments={})

    assert not result.isError
    assert json.loads(result.content[0].text)["error_count"] == 1
    assert constructor.call_args.kwargs.get("verify") is context
    assert hassio.called and standalone.called
    for route in (hassio, standalone):
        assert route.calls.last.request.extensions["timeout"] == {
            "connect": 30, "read": 30, "write": 30, "pool": 30,
        }


@respx.mock
async def test_get_error_log_falls_back_to_standalone_endpoint():
    """When /api/hassio/core/logs is unavailable (standalone Home Assistant
    install), get_error_log must fall back to /api/error_log."""
    import json

    respx.get("http://localhost:8123/api/hassio/core/logs").mock(
        return_value=httpx.Response(404, text="Not Found")
    )
    # ANSI color codes are stripped from the parsed output and excluded from counts.
    respx.get("http://localhost:8123/api/error_log").mock(
        return_value=httpx.Response(
            200,
            text="\x1b[31mERROR\x1b[0m [homeassistant.components.light] failed\n",
        )
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("get_error_log", arguments={})
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert "\x1b[" not in payload["log_text"], "ANSI codes must be stripped"
        assert payload["error_count"] == 1
        assert payload["integration_mentions"]["light"] == 1


# --- Filter tests (#34) -----------------------------------------------------

# Realistic sample log: mix of levels, integrations (bare + namespaced),
# entity IDs to grep, and enough lines to test `lines` truncation.
SAMPLE_LOG = (
    "2026-05-16 12:00:00 INFO (MainThread) [homeassistant.core] starting up\n"
    "2026-05-16 12:00:01 ERROR (MainThread) [homeassistant.components.mqtt] connection refused\n"
    "2026-05-16 12:00:02 WARNING (MainThread) [zwave_js] node 5 retrying\n"
    "2026-05-16 12:00:03 ERROR (MainThread) [homeassistant.components.zwave_js] command timeout on light.kitchen\n"
    "2026-05-16 12:00:04 INFO (MainThread) [homeassistant.components.light] turning on light.living_room\n"
    "2026-05-16 12:00:05 ERROR (MainThread) [homeassistant.components.mqtt] reconnect failed\n"
    "2026-05-16 12:00:06 WARNING (MainThread) [homeassistant.components.light] light.kitchen unavailable\n"
)


def _mock_hassio_log(text: str = SAMPLE_LOG):
    respx.get("http://localhost:8123/api/hassio/core/logs").mock(
        return_value=httpx.Response(200, text=text)
    )


@respx.mock
async def test_get_error_log_filter_by_level():
    """level=ERROR keeps only ERROR lines and recomputes counts."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log", arguments={"level": "ERROR"}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["error_count"] == 3
        assert payload["warning_count"] == 0
        assert payload["total_lines"] == 3
        assert "WARNING" not in payload["log_text"]
        assert "INFO" not in payload["log_text"]
        assert payload["filters_applied"] == {"level": "ERROR"}


@respx.mock
async def test_get_error_log_filter_by_integration_namespaced():
    """integration=mqtt matches [homeassistant.components.mqtt]."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log", arguments={"integration": "mqtt"}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["total_lines"] == 2
        assert payload["error_count"] == 2
        assert "zwave" not in payload["log_text"].lower()


@respx.mock
async def test_get_error_log_filter_by_integration_bare():
    """integration=zwave_js also matches the bare `[zwave_js]` form."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log", arguments={"integration": "zwave_js"}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        # Both `[zwave_js]` (bare) and `[homeassistant.components.zwave_js]`.
        assert payload["total_lines"] == 2


@respx.mock
async def test_get_error_log_filter_by_search_term():
    """search_term matches a substring, case-insensitive."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log", arguments={"search_term": "light.kitchen"}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["total_lines"] == 2
        assert all(
            "light.kitchen" in line.lower()
            for line in payload["log_text"].splitlines()
        )


@respx.mock
async def test_get_error_log_filter_by_lines_returns_tail():
    """lines=N returns only the last N lines after other filters."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log", arguments={"lines": 2}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["total_lines"] == 2
        # The last two lines of SAMPLE_LOG.
        assert "reconnect failed" in payload["log_text"]
        assert "light.kitchen unavailable" in payload["log_text"]


@pytest.mark.parametrize("lines", [0, -5])
@respx.mock
async def test_get_error_log_non_positive_lines_rejected(lines):
    """lines<=0 must not silently return the whole log."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log", arguments={"level": "ERROR", "lines": lines}
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["error"] == "lines must be positive"
        assert payload["log_text"] == ""
        assert payload["total_lines"] == 0
        assert payload["filters_applied"] == {"level": "ERROR", "lines": lines}


@respx.mock
async def test_get_error_log_filters_combine_and_stats_match_filtered():
    """Combined filters AND together; stats are computed over filtered text."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_error_log",
            arguments={"level": "ERROR", "integration": "mqtt"},
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["total_lines"] == 2
        assert payload["error_count"] == 2
        # integration_mentions should reflect mqtt-only output.
        assert payload["integration_mentions"].get("mqtt") == 2
        assert "zwave_js" not in payload["integration_mentions"]
        assert payload["filters_applied"] == {
            "level": "ERROR",
            "integration": "mqtt",
        }


SUBMODULE_LOG = (
    "2026-05-16 12:00:00 ERROR (MainThread) [homeassistant.components.mqtt.client] connection refused\n"
    "2026-05-16 12:00:01 WARNING (Recorder) [homeassistant.components.recorder.util] unclean shutdown\n"
    "2026-05-16 12:00:02 ERROR (MainThread) [custom_components.hacs] rate limit reached\n"
    "2026-05-16 12:00:03 ERROR (MainThread) [custom_components.hacs.base] download failed\n"
    "2026-05-16 12:00:04 ERROR (MainThread) [homeassistant.components.mqtt_room] no state\n"
    "2026-05-16 12:00:05 INFO (MainThread) [homeassistant.core] starting up\n"
)


@respx.mock
@pytest.mark.parametrize(
    ("integration", "expected_lines"),
    [
        ("mqtt", 1),
        ("MQTT", 1),
        ("recorder", 1),
        ("mqtt.client", 1),
        ("hacs", 2),
        ("custom_components.hacs", 1),
        ("homeassistant.core", 1),
        ("client", 0),
        ("core", 0),
    ],
)
async def test_get_error_log_integration_filter_matches_submodules(integration, expected_lines):
    import json
    respx.get("http://localhost:8123/api/hassio/core/logs").mock(
        return_value=httpx.Response(200, text=SUBMODULE_LOG)
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("get_error_log", arguments={"integration": integration})
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["total_lines"] == expected_lines


@respx.mock
async def test_get_error_log_mentions_count_submodules_under_integration():
    import json
    respx.get("http://localhost:8123/api/hassio/core/logs").mock(
        return_value=httpx.Response(200, text=SUBMODULE_LOG)
    )
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("get_error_log", arguments={})
        payload = json.loads(result.content[0].text)
        assert payload["integration_mentions"] == {
            "mqtt": 1,
            "recorder": 1,
            "hacs": 2,
            "mqtt_room": 1,
            "homeassistant.core": 1,
        }


@respx.mock
async def test_get_error_log_no_filters_applied_field_empty():
    """With no filters, filters_applied is an empty dict (not missing)."""
    import json
    _mock_hassio_log()
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool("get_error_log", arguments={})
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["filters_applied"] == {}
        assert payload["total_lines"] == 7


# --- History range + statistics tests (#30) ---------------------------------

@pytest.mark.parametrize("tool", ["get_history", "get_history_range"])
@pytest.mark.parametrize("attributes", [None, ["hvac_action"], []])
@respx.mock
async def test_history_attribute_selection(tool, attributes):
    import json

    def history(request):
        states = [
            {"state": mode, "last_changed": f"2026-05-15T0{i}:00:00Z",
             "attributes": {"hvac_action": action, "fan_mode": "auto"}}
            for i, (mode, action) in enumerate(
                [("off", "off"), ("cool", "cooling"), ("off", "off")]
            )
        ]
        if "minimal_response" in request.url.params:
            del states[1]["attributes"]
        elif "no_attributes" in request.url.params:
            for state in states:
                del state["attributes"]
        return httpx.Response(200, json=[states])

    route = respx.get(path__startswith="/api/history/period/").mock(side_effect=history)
    args = {"entity_id": "climate.hallway", "attributes": attributes}
    if tool == "get_history_range":
        args["start_time"] = "2026-05-15"
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(tool, arguments=args)

    assert not result.isError
    states = json.loads(result.content[0].text)["states"]
    assert len(states) == 3
    params = route.calls.last.request.url.params
    assert params.get("minimal_response") == ("true" if attributes is None else None)
    assert params.get("no_attributes") == ("true" if attributes == [] else None)
    if attributes is None:
        assert states[0]["attributes"]["fan_mode"] == "auto"
        assert "attributes" not in states[1]
    elif attributes:
        assert states[1]["attributes"] == {"hvac_action": "cooling"}
    else:
        assert all("attributes" not in state for state in states)


@pytest.mark.parametrize("tool", [
    "get_history", "get_history_range", "get_statistics", "get_statistics_range",
])
@pytest.mark.parametrize("limit", [0, -1])
async def test_non_positive_limit_fails_before_fetch(tool, limit, monkeypatch):
    import json

    is_history = "history" in tool
    fetch = AsyncMock(return_value=[] if is_history else {"statistics": [{"mean": 1}]})
    monkeypatch.setattr("app.server." + tool.replace("get_", "get_entity_"), fetch)
    args = {"entity_id": "sensor.power", "limit": limit}
    if tool.endswith("_range"):
        args["start_time"] = "2026-05-15"
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(tool, arguments=args)

    assert not result.isError
    payload = json.loads(result.content[0].text)
    assert payload.get("error") == "limit must be positive"
    assert payload["states" if is_history else "statistics"] == []
    fetch.assert_not_awaited()


@respx.mock
async def test_get_history_range_passes_window_to_ha():
    """get_history_range hits /api/history/period/<start> with end_time set,
    flattens HA's list-of-lists response, and reports first/last_changed."""
    import json
    history_payload = [[
        {"state": "on",  "last_changed": "2026-05-15T08:00:00+00:00"},
        {"state": "off", "last_changed": "2026-05-15T12:30:00+00:00"},
        {"state": "on",  "last_changed": "2026-05-15T18:00:00+00:00"},
    ]]
    route = respx.get(
        "http://localhost:8123/api/history/period/2026-05-15T00:00:00Z"
    ).mock(return_value=httpx.Response(200, json=history_payload))

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_history_range",
            arguments={
                "entity_id": "light.kitchen",
                "start_time": "2026-05-15T00:00:00Z",
                "end_time": "2026-05-16T00:00:00Z",
            },
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["entity_id"] == "light.kitchen"
        assert payload["count"] == 3
        assert payload["first_changed"] == "2026-05-15T08:00:00+00:00"
        assert payload["last_changed"] == "2026-05-15T18:00:00+00:00"
        # HA received our window as query params.
        assert route.called
        req = route.calls[0].request
        assert req.url.params["filter_entity_id"] == "light.kitchen"
        assert req.url.params["end_time"] == "2026-05-16T00:00:00Z"


@respx.mock
async def test_get_history_range_rejects_bad_window():
    """start_time >= end_time surfaces as a tool-level error, not a crash."""
    import json
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_history_range",
            arguments={
                "entity_id": "light.kitchen",
                "start_time": "2026-05-16T00:00:00Z",
                "end_time": "2026-05-15T00:00:00Z",
            },
        )
        assert not result.isError, "validation errors return as payloads"
        payload = json.loads(result.content[0].text)
        assert "error" in payload
        assert "before end_time" in payload["error"]


# WebSocket-backed tools (traces and statistics) are mocked at the `call_ws` boundary
# rather than spinning up a real WebSocket server — same approach the MCP
# SDK uses for its own protocol tests. This keeps these tests fast
# and deterministic; the wire-level WS auth handshake is covered by
# tests/test_ws.py.

@pytest.mark.parametrize("options, count", [({}, 10), ({"limit": 1}, 1)])
async def test_list_automation_traces_limits_newest_runs(monkeypatch, options, count):
    runs = [
        {"run_id": str(i), "timestamp": {"start": f"2026-05-16T00:{i:02}:00Z"},
         "state": "stopped", "script_execution": "finished"}
        for i in range(11)
    ]
    runs[-1].update(script_execution="error", error="Light unavailable")
    call_ws = AsyncMock(return_value=runs)
    monkeypatch.setattr("app.ws.call_ws", call_ws)
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "list_automation_traces", {"automation_id": "123", **options}
        )

    assert not result.isError
    traces = result.structuredContent["traces"]
    assert len(traces) == count
    assert traces[0] == runs[-1]
    call_ws.assert_awaited_once_with("trace/list", domain="automation", item_id="123")


@pytest.mark.parametrize("limit", [0, -1])
async def test_list_automation_traces_rejects_non_positive_limit(monkeypatch, limit):
    call_ws = AsyncMock()
    monkeypatch.setattr("app.ws.call_ws", call_ws)
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "list_automation_traces", {"automation_id": "123", "limit": limit}
        )

    assert result.structuredContent["error"] == "limit must be positive"
    assert result.structuredContent["traces"] == []
    call_ws.assert_not_awaited()


async def test_get_automation_trace_preserves_steps(monkeypatch):
    trace = {
        "run_id": "abc", "state": "stopped", "error": "Light unavailable",
        "trace": {
            "trigger/0": [{"timestamp": "2026-05-16T00:00:00Z"}],
            "condition/0": [{"result": {"result": True}}],
            "action/0": [{"error": "Light unavailable"}],
        },
    }
    call_ws = AsyncMock(return_value=trace)
    monkeypatch.setattr("app.ws.call_ws", call_ws)
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_automation_trace", {"automation_id": "123", "run_id": "abc"}
        )

    assert not result.isError
    assert result.structuredContent == trace
    call_ws.assert_awaited_once_with(
        "trace/get", domain="automation", item_id="123", run_id="abc"
    )


async def test_get_statistics_calls_recorder_period(monkeypatch):
    """get_statistics sends recorder/statistics_during_period over WS and
    returns the flattened list for the requested entity."""
    import json
    calls: list = []

    async def fake_call_ws(message_type, **payload):
        calls.append((message_type, payload))
        return {
            "sensor.power": [
                {"start": "2026-05-16T00:00:00+00:00",
                 "end":   "2026-05-16T01:00:00+00:00",
                 "mean": 450.0, "min": 100.0, "max": 1200.0},
                {"start": "2026-05-16T01:00:00+00:00",
                 "end":   "2026-05-16T02:00:00+00:00",
                 "mean": 520.0, "min": 200.0, "max": 1500.0},
            ]
        }

    monkeypatch.setattr("app.hass.call_ws", fake_call_ws, raising=False)
    # The function imports `call_ws` lazily inside the body, so also patch
    # the source so the import resolves to our fake.
    monkeypatch.setattr("app.ws.call_ws", fake_call_ws)

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_statistics",
            arguments={"entity_id": "sensor.power", "hours": 2, "period": "hour"},
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["entity_id"] == "sensor.power"
        assert payload["period"] == "hour"
        assert len(payload["statistics"]) == 2
        assert payload["statistics"][0]["mean"] == 450.0

    assert len(calls) == 1
    msg_type, kw = calls[0]
    assert msg_type == "recorder/statistics_during_period"
    assert kw["statistic_ids"] == ["sensor.power"]
    assert kw["period"] == "hour"


async def test_get_statistics_range_validates_period(monkeypatch):
    """An invalid period surfaces as a tool-level error, no WS call made."""
    import json
    called = False

    async def fake_call_ws(*a, **kw):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr("app.ws.call_ws", fake_call_ws)

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_statistics_range",
            arguments={
                "entity_id": "sensor.power",
                "start_time": "2026-05-15T00:00:00Z",
                "end_time": "2026-05-16T00:00:00Z",
                "period": "fortnight",
            },
        )
        payload = json.loads(result.content[0].text)
        assert "error" in payload
        assert "period" in payload["error"]
        assert not called, "WS must not be hit when validation fails"


async def test_get_statistics_range_passes_explicit_window(monkeypatch):
    """get_statistics_range forwards user-supplied start/end exactly."""
    import json
    captured: Dict[str, Any] = {}

    async def fake_call_ws(message_type, **payload):
        captured["payload"] = payload
        return {"sensor.energy": []}

    monkeypatch.setattr("app.ws.call_ws", fake_call_ws)

    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.call_tool(
            "get_statistics_range",
            arguments={
                "entity_id": "sensor.energy",
                "start_time": "2026-01-01T00:00:00Z",
                "end_time": "2026-02-01T00:00:00Z",
                "period": "day",
            },
        )
        assert not result.isError
        payload = json.loads(result.content[0].text)
        assert payload["statistics"] == []

    assert captured["payload"]["start_time"] == "2026-01-01T00:00:00Z"
    assert captured["payload"]["end_time"] == "2026-02-01T00:00:00Z"
    assert captured["payload"]["period"] == "day"


async def test_all_tools_expose_mcp_annotations():
    """Every registered tool exposes explicit MCP ToolAnnotations hints."""
    read_only_tools = {
        "get_version",
        "get_entity",
        "list_entities",
        "get_entities_by_area",
        "search_entities_tool",
        "domain_summary_tool",
        "system_overview",
        "list_automations",
        "get_automation_config",
        "get_script_config",
        "list_automation_traces",
        "get_automation_trace",
        "list_dashboards",
        "get_dashboard_config",
        "list_view_sections",
        "list_dashboard_backups",
        "render_template",
        "get_history",
        "get_history_range",
        "get_statistics",
        "get_statistics_range",
        "get_error_log",
    }
    destructive_tools = {
        "entity_action",
        "restart_ha",
        "call_service_tool",
        "set_dashboard_config",
        "update_card",
        "remove_card",
        "remove_view",
        "update_view",
        "restore_dashboard",
    }
    non_idempotent_destructive_tools = {
        "entity_action",
        "restart_ha",
        "call_service_tool",
        "remove_card",
        "remove_view",
        "restore_dashboard",
    }
    async with create_connected_server_and_client_session(
        mcp._mcp_server, raise_exceptions=True
    ) as client:
        result = await client.list_tools()
        assert len(result.tools) == len(EXPECTED_TOOLS)
        for tool in result.tools:
            ann = tool.annotations
            assert ann is not None, f"Tool {tool.name} is missing annotations"
            assert ann.readOnlyHint is not None, f"Tool {tool.name} missing readOnlyHint"
            assert ann.destructiveHint is not None, f"Tool {tool.name} missing destructiveHint"
            assert ann.idempotentHint is not None, f"Tool {tool.name} missing idempotentHint"
            assert ann.openWorldHint is not None, f"Tool {tool.name} missing openWorldHint"
            if tool.name in read_only_tools:
                assert ann.readOnlyHint is True, f"{tool.name} should be readOnlyHint=True"
                assert ann.destructiveHint is False, f"{tool.name} should be destructiveHint=False"
            else:
                assert ann.readOnlyHint is False, f"{tool.name} should be readOnlyHint=False"
            if tool.name in destructive_tools:
                assert ann.destructiveHint is True, f"{tool.name} should be destructiveHint=True"
            if tool.name in non_idempotent_destructive_tools:
                assert ann.idempotentHint is False, f"{tool.name} should be idempotentHint=False"
            if tool.name == "call_service_tool":
                assert ann.openWorldHint is True
            else:
                assert ann.openWorldHint is False
