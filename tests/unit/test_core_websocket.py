"""Unit tests for the Home Assistant WebSocket client, against a real local server."""

import json
from unittest.mock import patch

import pytest
import websockets

from app.core import websocket as ws_module
from app.core.readonly import ReadOnlyError
from app.core.websocket import HassWebSocket, HassWebSocketError, get_ws_url


class FakeHass:
    """A minimal Home Assistant WebSocket server."""

    def __init__(self, token: str = "good-token") -> None:
        self.token = token
        self.received: list[dict] = []
        self.connections = 0
        self.drop_next = False
        self.server = None
        self.port = 0

    async def handler(self, connection) -> None:
        self.connections += 1
        await connection.send(json.dumps({"type": "auth_required"}))
        auth = json.loads(await connection.recv())
        if auth.get("access_token") != self.token:
            await connection.send(json.dumps({"type": "auth_invalid", "message": "Invalid token"}))
            return
        await connection.send(json.dumps({"type": "auth_ok"}))
        async for raw in connection:
            message = json.loads(raw)
            self.received.append(message)
            if self.drop_next:
                self.drop_next = False
                await connection.close()
                return
            await self.answer(connection, message)

    async def answer(self, connection, message: dict) -> None:
        kind, message_id = message["type"], message["id"]
        if kind == "fail":
            reply = {
                "id": message_id,
                "type": "result",
                "success": False,
                "error": {"code": "not_found", "message": "Nope"},
            }
        elif kind == "render_template":
            await connection.send(
                json.dumps({"id": message_id, "type": "result", "success": True, "result": None})
            )
            reply = {"id": message_id, "type": "event", "event": {"result": "42"}}
        else:
            # An unrelated message first: the client must skip it.
            await connection.send(json.dumps({"id": 9999, "type": "event", "event": {}}))
            reply = {"id": message_id, "type": "result", "success": True, "result": {"echo": kind}}
        await connection.send(json.dumps(reply))

    async def __aenter__(self) -> "FakeHass":
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:
        self.server.close()
        await self.server.wait_closed()


@pytest.fixture
async def hass():
    async with FakeHass() as server:
        with (
            patch("app.config.HA_URL", f"http://127.0.0.1:{server.port}"),
            patch("app.config.HA_TOKEN", "good-token"),
            patch("app.config.READ_ONLY", False),
        ):
            yield server


class TestUrl:
    @pytest.mark.parametrize(
        ("ha_url", "expected"),
        [
            ("http://ha.local:8123", "ws://ha.local:8123/api/websocket"),
            ("https://ha.example.com/", "wss://ha.example.com/api/websocket"),
        ],
    )
    def test_ws_url(self, ha_url, expected):
        with patch("app.config.HA_URL", ha_url):
            assert get_ws_url() == expected

    def test_ssl_context(self):
        assert ws_module._ssl_context("ws://x") is None
        with patch("app.config.get_ssl_verify_value", return_value=True):
            assert ws_module._ssl_context("wss://x").check_hostname is True
        with patch("app.config.get_ssl_verify_value", return_value=False):
            assert ws_module._ssl_context("wss://x").check_hostname is False


class TestCommands:
    @pytest.mark.asyncio
    async def test_command_returns_result_and_drops_none(self, hass):
        socket = HassWebSocket()
        try:
            result = await socket.command("config/area_registry/list", unused=None, keep=1)
            assert result == {"echo": "config/area_registry/list"}
            assert hass.received[0] == {"type": "config/area_registry/list", "keep": 1, "id": 1}
        finally:
            await socket.close()

    @pytest.mark.asyncio
    async def test_connection_is_reused_and_ids_increase(self, hass):
        socket = HassWebSocket()
        try:
            await socket.command("tag/list")
            await socket.command("b/list")
            assert hass.connections == 1
            assert [m["id"] for m in hass.received] == [1, 2]
        finally:
            await socket.close()

    @pytest.mark.asyncio
    async def test_error_result_raises_with_code(self, hass):
        socket = HassWebSocket()
        try:
            with pytest.raises(HassWebSocketError, match="Nope") as error:
                await socket.command("fail")
            assert error.value.code == "not_found"
        finally:
            await socket.close()

    @pytest.mark.asyncio
    async def test_wait_event_returns_the_event(self, hass):
        socket = HassWebSocket()
        try:
            event = await socket.command("render_template", wait_event=True, template="{{ 42 }}")
            assert event == {"result": "42"}
        finally:
            await socket.close()

    @pytest.mark.asyncio
    async def test_read_is_retried_after_a_dropped_connection(self, hass):
        socket = HassWebSocket()
        try:
            await socket.command("tag/list")
            hass.drop_next = True
            assert await socket.command("zone/list") == {"echo": "zone/list"}
            assert hass.connections == 2
        finally:
            await socket.close()

    @pytest.mark.asyncio
    async def test_write_is_not_retried_after_a_dropped_connection(self, hass):
        socket = HassWebSocket()
        try:
            hass.drop_next = True
            with pytest.raises(HassWebSocketError, match="connection lost"):
                await socket.command("config/area_registry/create", name="Office")
            writes = [m for m in hass.received if m["type"] == "config/area_registry/create"]
            assert len(writes) == 1
        finally:
            await socket.close()

    @pytest.mark.asyncio
    async def test_invalid_token(self, hass):
        socket = HassWebSocket()
        with (
            patch("app.config.HA_TOKEN", "bad"),
            pytest.raises(HassWebSocketError, match="Authentication failed"),
        ):
            await socket.command("tag/list")

    @pytest.mark.asyncio
    async def test_missing_token(self, hass):
        with (
            patch("app.config.HA_TOKEN", ""),
            pytest.raises(HassWebSocketError, match="token"),
        ):
            await HassWebSocket().command("a/list")

    @pytest.mark.asyncio
    async def test_unreachable_server(self):
        with (
            patch("app.config.HA_URL", "http://127.0.0.1:1"),
            patch("app.config.HA_TOKEN", "t"),
            pytest.raises(HassWebSocketError, match="Cannot connect"),
        ):
            await HassWebSocket().command("a/list")

    @pytest.mark.asyncio
    async def test_read_only_blocks_write_before_connecting(self, hass):
        socket = HassWebSocket()
        with patch("app.config.READ_ONLY", True):
            with pytest.raises(ReadOnlyError):
                await socket.command("config/area_registry/create", name="Office")
            assert hass.connections == 0
            assert await socket.command("config/area_registry/list") == {
                "echo": "config/area_registry/list"
            }
        await socket.close()

    @pytest.mark.asyncio
    async def test_module_level_helpers(self, hass):
        try:
            assert await ws_module.ws_command("x/list") == {"echo": "x/list"}
        finally:
            await ws_module.cleanup_websocket()
        assert ws_module._socket._connection is None


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["type", "id"])
async def test_a_parameter_cannot_replace_the_command(key):
    """The envelope fields are refused before anything is sent or connected."""
    from app.core.websocket import HassWebSocket, HassWebSocketError  # noqa: PLC0415

    with pytest.raises(HassWebSocketError, match="Reserved parameter"):
        await HassWebSocket().command("config/area_registry/list", **{key: "call_service"})
