"""WebSocket client for Home Assistant.

A large part of Home Assistant (registries, dashboards, long-term statistics, traces)
is only reachable through the WebSocket API. This module keeps one authenticated
connection and sends commands over it one at a time.

Usage:
    areas = await ws_command("config/area_registry/list")
    await ws_command("config/area_registry/create", name="Office")
"""

import asyncio
import json
import logging
import ssl
from typing import Any

import websockets
from websockets.exceptions import WebSocketException

from app import config
from app.core.readonly import check_ws_command, is_safe_ws_command

logger = logging.getLogger(__name__)

# Home Assistant sends large payloads (entity registry, dashboards).
_MAX_MESSAGE_SIZE = 64 * 1024 * 1024
_DEFAULT_TIMEOUT = 30.0


class _Null:
    """Marks a parameter that must be sent as JSON ``null`` instead of being dropped."""

    def __repr__(self) -> str:
        return "NULL"


# ``ws_command(..., area_id=NULL)`` sends ``"area_id": null`` (to clear a value), while
# ``area_id=None`` leaves the parameter out.
NULL = _Null()


# Fields of the message envelope: a command parameter may not use these names.
_RESERVED_KEYS = frozenset({"type", "id"})


class HassWebSocketError(Exception):
    """A WebSocket command failed or the connection could not be established."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


def get_ws_url() -> str:
    """Build the WebSocket URL from HA_URL.

    Returns:
        ``ws://`` or ``wss://`` URL ending in ``/api/websocket``.
    """
    base = config.HA_URL.rstrip("/")
    if base.startswith("https://"):
        base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://") :]
    return f"{base}/api/websocket"


def _ssl_context(url: str) -> ssl.SSLContext | None:
    """Return the TLS context matching HA_SSL_VERIFY, or None for plain ws://."""
    if not url.startswith("wss://"):
        return None
    verify = config.get_ssl_verify_value()
    if verify is False:
        # Explicit opt-in (HA_SSL_VERIFY=false), same policy as the REST client.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    if isinstance(verify, str):
        return ssl.create_default_context(cafile=verify)
    return ssl.create_default_context()


class HassWebSocket:
    """One authenticated connection to Home Assistant, used serially."""

    def __init__(self) -> None:
        self._connection: Any = None
        self._next_id = 1
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        """Return a lock bound to the running loop (a new loop drops the old connection)."""
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._lock = asyncio.Lock()
            self._loop = loop
            self._connection = None
        return self._lock

    async def _connect(self) -> None:
        """Open the connection and authenticate."""
        if not config.HA_TOKEN:
            raise HassWebSocketError("No Home Assistant token provided. Please set HA_TOKEN.")
        url = get_ws_url()
        try:
            connection = await websockets.connect(
                url, ssl=_ssl_context(url), max_size=_MAX_MESSAGE_SIZE
            )
        except (OSError, WebSocketException, TimeoutError) as e:
            raise HassWebSocketError(f"Cannot connect to Home Assistant at {url}: {e}") from e

        try:
            hello = json.loads(await connection.recv())
            if hello.get("type") != "auth_required":
                raise HassWebSocketError(f"Unexpected handshake message: {hello.get('type')}")
            await connection.send(json.dumps({"type": "auth", "access_token": config.HA_TOKEN}))
            answer = json.loads(await connection.recv())
            if answer.get("type") != "auth_ok":
                raise HassWebSocketError(
                    f"Authentication failed: {answer.get('message', answer.get('type'))}",
                    code="auth_invalid",
                )
        except BaseException:
            await connection.close()
            raise
        self._connection = connection
        self._next_id = 1

    async def close(self) -> None:
        """Close the connection if it is open."""
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                await connection.close()
            except Exception as e:  # pragma: no cover - best effort
                logger.debug(f"Error closing WebSocket: {e}")

    async def _exchange(self, message: dict[str, Any], wait_event: bool, timeout: float) -> Any:
        """Send one command on the open connection and wait for its answer."""
        message_id = self._next_id
        self._next_id += 1
        await self._connection.send(json.dumps({**message, "id": message_id}))

        while True:
            raw = await asyncio.wait_for(self._connection.recv(), timeout=timeout)
            answer = json.loads(raw)
            if answer.get("id") != message_id:
                continue
            kind = answer.get("type")
            if kind == "result":
                if not answer.get("success", False):
                    error = answer.get("error") or {}
                    raise HassWebSocketError(
                        error.get("message", "Unknown error"), code=error.get("code")
                    )
                if not wait_event:
                    return answer.get("result")
            elif kind == "event" and wait_event:
                # Commands such as render_template or system_health/info answer with an
                # event after an empty result.
                return answer.get("event")

    async def command(
        self,
        command_type: str,
        timeout: float = _DEFAULT_TIMEOUT,
        wait_event: bool = False,
        **payload: Any,
    ) -> Any:
        """Send a command and return its result.

        Args:
            command_type: The Home Assistant command, e.g. ``config/area_registry/list``.
            timeout: Seconds to wait for the answer.
            wait_event: Return the first event of a subscription-style command instead
                of its (empty) result.
            **payload: Command parameters; ``None`` values are dropped.

        Returns:
            The ``result`` field of the answer, or the first event.

        Raises:
            ReadOnlyError: If read-only mode is on and the command is not a known read.
            HassWebSocketError: If the command fails or the connection is lost.
        """
        reserved = sorted(_RESERVED_KEYS.intersection(payload))
        if reserved:
            # A parameter named "type" would replace the command itself.
            raise HassWebSocketError(
                f"Reserved parameter name(s) {', '.join(reserved)} cannot be sent with a command",
                code="invalid_format",
            )
        message = {
            "type": command_type,
            **{k: (None if v is NULL else v) for k, v in payload.items() if v is not None},
        }
        check_ws_command(message)

        async with self._get_lock():
            last_error: Exception | None = None
            for attempt in range(2):
                sent = False
                try:
                    if self._connection is None:
                        await self._connect()
                    sent = True
                    return await self._exchange(message, wait_event, timeout)
                except HassWebSocketError:
                    raise
                except TimeoutError as e:
                    await self.close()
                    raise HassWebSocketError(
                        f"Timeout waiting for Home Assistant to answer {command_type}"
                    ) from e
                except (OSError, WebSocketException) as e:
                    last_error = e
                    await self.close()
                    logger.debug(f"WebSocket error on attempt {attempt + 1}: {e}")
                    # Only reads are retried: a write may already have been applied.
                    if sent and not is_safe_ws_command(message):
                        break
            raise HassWebSocketError(f"WebSocket connection lost: {last_error}")


_socket = HassWebSocket()


async def ws_command(
    command_type: str,
    timeout: float = _DEFAULT_TIMEOUT,
    wait_event: bool = False,
    **payload: Any,
) -> Any:
    """Send a WebSocket command to Home Assistant and return its result.

    Args:
        command_type: The command, e.g. ``config/area_registry/list``.
        timeout: Seconds to wait for the answer.
        wait_event: Return the first event of a subscription-style command.
        **payload: Command parameters; ``None`` values are dropped.

    Returns:
        The command result.

    Examples:
        areas = await ws_command("config/area_registry/list")
        stats = await ws_command(
            "recorder/statistics_during_period",
            start_time="2026-01-01T00:00:00Z",
            statistic_ids=["sensor.temperature"],
            period="month",
        )
    """
    return await _socket.command(command_type, timeout=timeout, wait_event=wait_event, **payload)


async def cleanup_websocket() -> None:
    """Close the shared WebSocket connection."""
    await _socket.close()
