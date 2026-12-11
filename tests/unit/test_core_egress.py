"""Unit tests for the outgoing HTTP guard."""

from unittest.mock import patch

import httpx
import pytest

from app.core import client as client_module
from app.core.client import get_client as real_get_client
from app.core.egress import EgressError, check_http_endpoint, check_raw_url

HA = "http://ha.local:8123"

# conftest replaces httpx.AsyncClient with a mock for every test; keep the real one.
RealAsyncClient = httpx.AsyncClient


@pytest.fixture(autouse=True)
def ha_url():
    with patch("app.config.HA_URL", HA):
        yield


class TestRawUrl:
    """The URL is inspected as written, before httpx resolves it."""

    @pytest.mark.parametrize(
        "path",
        [
            "/api/states/light.salon",
            "/api/history/period/2026-12-11T10:00:00+00:00",
            "/api/config/automation/config/1700000000000",
            "/api/webhook/my-hook_1",
        ],
    )
    def test_plain_paths_pass(self, path):
        check_raw_url(HA + path)

    @pytest.mark.parametrize(
        "identifier",
        [
            "x/../../diagnostics/config_entry/abc",
            "..",
            "./x",
            "light.a?filter=1",
            "light.a#frag",
            "%2e%2e/config",
            "a\\..\\b",
            "light.a b",
            "light.a\n",
        ],
    )
    def test_tampered_identifiers_are_refused(self, identifier):
        with pytest.raises(EgressError):
            check_raw_url(f"{HA}/api/states/{identifier}")


class TestEndpointAllowlist:
    """Only the endpoints this server uses may be called."""

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/api/states"),
            ("GET", "/api/states/sensor.temperature_salon"),
            ("GET", "/api/config"),
            ("GET", "/api/error_log"),
            ("GET", "/api/calendars/calendar.famille"),
            ("GET", "/api/camera_proxy/camera.porte"),
            ("GET", "/api/logbook/2026-12-11T10:00:00+00:00"),
            ("GET", "/api/hassio/addons/core_ssh/logs"),
            ("GET", "/api/config/config_entries/entry"),
            ("POST", "/api/template"),
            ("POST", "/api/services/light/turn_on"),
            ("POST", "/api/webhook/abc123"),
            ("POST", "/api/events/my_event"),
            ("DELETE", "/api/config/script/config/my_script"),
        ],
    )
    def test_known_endpoints_pass(self, method, path):
        check_http_endpoint(method, HA + path)

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/api/diagnostics/config_entry/abc"),
            ("GET", "/api/webhook/abc123"),
            ("GET", "/api/hassio/supervisor/info"),
            ("GET", "/api/hassio/addons/core_ssh/options"),
            ("GET", "/auth/providers"),
            ("GET", "/api/states/Not An Entity"),
            ("GET", "/local/secrets.yaml"),
            ("PUT", "/api/states/light.a"),
            ("PATCH", "/api/states/light.a"),
            ("POST", "/api/states/light.a"),
            ("DELETE", "/api/states/light.a"),
        ],
    )
    def test_other_endpoints_are_refused(self, method, path):
        with pytest.raises(EgressError):
            check_http_endpoint(method, HA + path)

    def test_other_hosts_are_refused(self):
        with pytest.raises(EgressError, match="host"):
            check_http_endpoint("GET", "http://evil.example/api/states")

    def test_base_path_is_supported(self):
        with patch("app.config.HA_URL", "https://proxy.example/ha"):
            check_http_endpoint("GET", "https://proxy.example/ha/api/states")
            with pytest.raises(EgressError):
                check_http_endpoint("GET", "https://proxy.example/other/api/states")


class TestRealClient:
    """End to end with the real httpx client: nothing tampered leaves the process."""

    async def _client(self, sent):
        async def transport(request: httpx.Request) -> httpx.Response:
            sent.append(f"{request.method} {request.url.path}")
            return httpx.Response(200, json={})

        with (
            patch.object(client_module, "_client", None),
            patch("httpx.AsyncClient", RealAsyncClient),
        ):
            client = await real_get_client()
        client._transport = httpx.MockTransport(transport)
        client._mounts = {}
        return client

    @pytest.mark.asyncio
    async def test_traversal_never_reaches_home_assistant(self):
        sent: list[str] = []
        client = await self._client(sent)
        try:
            for identifier in (
                "x/../../diagnostics/config_entry/abc",
                "x/../../webhook/secret",
                "light.a?x=1",
            ):
                with pytest.raises(EgressError):
                    await client.get(f"{HA}/api/states/{identifier}")
            with pytest.raises(EgressError):
                await client.get(f"{HA}/api/diagnostics/config_entry/abc")
            assert sent == []

            await client.get(f"{HA}/api/states/light.salon")
            await client.get(f"{HA}/api/states", params={"a": "b"})
            await client.post(
                f"{HA}/api/services/weather/get_forecasts", params={"return_response": ""}
            )
            assert sent == [
                "GET /api/states/light.salon",
                "GET /api/states",
                "POST /api/services/weather/get_forecasts",
            ]
        finally:
            await client.aclose()
