"""Unit tests for read-only mode: transport guard and tool registry."""

from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.core import readonly, registry
from app.core.client import enforce_read_only
from app.core.client import get_client as real_get_client

# conftest replaces httpx.AsyncClient with a mock for every test; keep the real one.
RealAsyncClient = httpx.AsyncClient
from app.core.readonly import ReadOnlyError


@pytest.fixture
def read_only():
    """Turn read-only mode on."""
    with patch("app.config.READ_ONLY", True):
        yield


class TestHttpGuard:
    """HTTP requests are allowed only when they cannot change Home Assistant."""

    @pytest.mark.parametrize(
        ("method", "url"),
        [
            ("GET", "http://ha:8123/api/states"),
            ("HEAD", "http://ha:8123/api/"),
            ("POST", "http://ha:8123/api/template"),
            ("POST", "http://ha:8123/api/config/core/check_config"),
            ("POST", "http://ha:8123/api/services/calendar/get_events?return_response"),
            ("POST", "http://ha:8123/api/services/weather/get_forecasts"),
        ],
    )
    def test_reads_are_safe(self, method, url):
        assert readonly.is_safe_http_request(method, url)

    @pytest.mark.parametrize(
        ("method", "url"),
        [
            ("POST", "http://ha:8123/api/services/light/turn_on"),
            ("POST", "http://ha:8123/api/services/homeassistant/restart"),
            ("POST", "http://ha:8123/api/states/sensor.x"),
            ("POST", "http://ha:8123/api/events/my_event"),
            ("POST", "http://ha:8123/api/webhook/abc"),
            ("POST", "http://ha:8123/api/config/automation/config/123"),
            ("DELETE", "http://ha:8123/api/config/automation/config/123"),
            ("PUT", "http://ha:8123/api/anything"),
            ("PATCH", "http://ha:8123/api/anything"),
            # A safe path used as a prefix or a query string must not unlock a write.
            ("POST", "http://ha:8123/api/template/../services/light/turn_on"),
            ("POST", "http://ha:8123/api/services/light/turn_on?x=/api/template"),
            ("POST", "http://ha:8123/api/services/calendar/get_events/extra"),
        ],
    )
    def test_writes_are_not_safe(self, method, url):
        assert not readonly.is_safe_http_request(method, url)

    def test_check_does_nothing_when_mode_is_off(self):
        with patch("app.config.READ_ONLY", False):
            readonly.check_http_request("POST", "http://ha:8123/api/services/light/turn_on")

    def test_check_raises_when_mode_is_on(self, read_only):
        with pytest.raises(ReadOnlyError, match="Read-only mode"):
            readonly.check_http_request("POST", "http://ha:8123/api/services/light/turn_on")
        readonly.check_http_request("GET", "http://ha:8123/api/states")

    @pytest.mark.asyncio
    async def test_client_hook_blocks_write_before_it_is_sent(self, read_only):
        sent = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, json={})

        async with RealAsyncClient(
            transport=httpx.MockTransport(handler),
            event_hooks={"request": [enforce_read_only]},
        ) as client:
            with pytest.raises(ReadOnlyError):
                await client.post("http://ha:8123/api/services/light/turn_on", json={})
            with pytest.raises(ReadOnlyError):
                await client.delete("http://ha:8123/api/config/automation/config/1")
            assert sent == []
            await client.get("http://ha:8123/api/states")
            await client.post("http://ha:8123/api/template", json={"template": "{{ 1 }}"})
            assert len(sent) == 2

    @pytest.mark.asyncio
    async def test_real_client_is_built_with_the_hook(self):
        from app.core import client as client_module

        with patch.object(client_module, "_client", None):
            await real_get_client()
            hooks = httpx.AsyncClient.call_args.kwargs["event_hooks"]["request"]
            assert [hook.__name__ for hook in hooks] == [
                "enforce_known_endpoint",
                "enforce_read_only",
            ]


class TestWebSocketGuard:
    """WebSocket commands are allowed only when they are known reads."""

    @pytest.mark.parametrize(
        "message",
        [
            {"type": "config/area_registry/list"},
            {"type": "config/entity_registry/get", "entity_id": "light.x"},
            {"type": "recorder/statistics_during_period"},
            {"type": "lovelace/config"},
            {"type": "input_boolean/list"},
            {"type": "trace/get"},
            {"type": "supervisor/api", "endpoint": "/addons", "method": "get"},
            {"type": "supervisor/api", "endpoint": "/addons"},
            {"type": "call_service", "domain": "todo", "service": "get_items"},
        ],
    )
    def test_reads_are_safe(self, message):
        assert readonly.is_safe_ws_command(message)

    @pytest.mark.parametrize(
        "message",
        [
            {"type": "config/area_registry/create", "name": "x"},
            {"type": "config/area_registry/delete", "area_id": "x"},
            {"type": "config/entity_registry/update", "entity_id": "light.x"},
            {"type": "config/entity_registry/remove", "entity_id": "light.x"},
            {"type": "lovelace/config/save"},
            {"type": "lovelace/config/delete"},
            {"type": "input_boolean/create"},
            {"type": "call_service", "domain": "light", "service": "turn_on"},
            {"type": "supervisor/api", "endpoint": "/addons/x/restart", "method": "post"},
            {"type": "fire_event", "event_type": "x"},
            {"type": "backup/generate"},
            {"type": "something/unknown"},
            # "<anything>/list" is not a read by itself: these hold credentials.
            {"type": "application_credentials/list"},
            {"type": "auth/list"},
            {"type": "backup/config/info"},
            # Supervisor reads are limited to the endpoints this server filters.
            {"type": "supervisor/api", "endpoint": "/addons/core_ssh/options/config"},
            {"type": "supervisor/api", "endpoint": "/backups/abc/download"},
            {"type": "supervisor/api", "endpoint": "/addons/../auth"},
            {"type": ""},
            {},
        ],
    )
    def test_writes_and_unknown_commands_are_not_safe(self, message):
        assert not readonly.is_safe_ws_command(message)

    def test_check_raises_only_when_mode_is_on(self):
        message = {"type": "config/area_registry/create"}
        with patch("app.config.READ_ONLY", False):
            readonly.check_ws_command(message)
        with patch("app.config.READ_ONLY", True), pytest.raises(ReadOnlyError):
            readonly.check_ws_command(message)


class TestRegistry:
    """Tools are exposed, hidden or restricted according to the mode."""

    @pytest.fixture(autouse=True)
    def clean_registry(self):
        saved = dict(registry.TOOL_REGISTRY)
        registry.TOOL_REGISTRY.clear()
        yield
        registry.TOOL_REGISTRY.clear()
        registry.TOOL_REGISTRY.update(saved)

    @staticmethod
    def _mcp():
        mcp = MagicMock()
        mcp.registered = []
        mcp.tool.return_value = lambda func: mcp.registered.append(func) or func
        return mcp

    def test_everything_is_registered_when_mode_is_off(self):
        async def reader() -> dict:
            return {}

        async def writer() -> dict:
            return {}

        mcp = self._mcp()
        with patch("app.config.READ_ONLY", False):
            assert registry.register_tool(mcp, "reader", reader)
            assert registry.register_tool(mcp, "writer", writer, registry.WRITE)
        assert len(mcp.registered) == 2
        assert registry.get_registry_summary()["tools_hidden"] == []

    def test_write_tools_are_hidden_in_read_only(self, read_only):
        async def reader() -> dict:
            return {}

        async def writer() -> dict:
            return {}

        mcp = self._mcp()
        assert registry.register_tool(mcp, "reader", reader)
        assert not registry.register_tool(mcp, "writer", writer, registry.WRITE)
        assert len(mcp.registered) == 1
        summary = registry.get_registry_summary()
        assert summary["read_only"] is True
        assert summary["tools_exposed"] == ["reader"]
        assert summary["tools_hidden"] == ["writer"]

    @pytest.mark.asyncio
    async def test_mixed_tool_refuses_write_actions_in_read_only(self, read_only):
        calls = []

        async def manage(action: str, target: str | None = None) -> dict:
            calls.append(action)
            return {"done": action}

        mcp = self._mcp()
        registry.register_tool(mcp, "label", manage, write_actions={"action": ["fire"]})
        tool = mcp.registered[0]

        assert await tool(action="list") == {"done": "list"}
        refused = await tool(action="fire")
        assert "Read-only mode" in refused["error"]
        assert "Read-only mode" in (await tool("fire"))["error"]
        assert calls == ["list"]
        assert registry.get_registry_summary()["restricted_actions"] == {
            "manage": {"action": ["fire"]}
        }

    @pytest.mark.asyncio
    async def test_mixed_tool_is_untouched_when_mode_is_off(self):
        async def manage(action: str) -> dict:
            return {"done": action}

        mcp = self._mcp()
        with patch("app.config.READ_ONLY", False):
            registry.register_tool(mcp, "manage", manage, write_actions={"action": ["fire"]})
            assert await mcp.registered[0](action="fire") == {"done": "fire"}

    def test_invalid_access_is_rejected(self):
        async def tool() -> dict:
            return {}

        with pytest.raises(ValueError, match="Invalid access"):
            registry.register_tool(self._mcp(), "x", tool, "admin")
