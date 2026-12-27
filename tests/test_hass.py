import pytest
import asyncio
from unittest.mock import MagicMock, patch, AsyncMock
import json
import httpx
from typing import Dict, List, Any

from app.hass import get_entity_state, call_service, get_entities, get_automations, handle_api_errors

class TestHassAPI:
    """Test the Home Assistant API functions."""

    @pytest.mark.asyncio
    async def test_get_entities(self, mock_config):
        """Test getting all entities."""
        # Mock response data
        mock_states = [
            {"entity_id": "light.living_room", "state": "on", "attributes": {"brightness": 255}},
            {"entity_id": "switch.kitchen", "state": "off", "attributes": {}}
        ]
        
        # Create mock response
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = mock_states
        
        # Create properly awaitable mock
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        
        # Setup client mocking
        with patch('app.hass.get_client', return_value=mock_client):
            with patch('app.hass.HA_URL', mock_config["hass_url"]):
                with patch('app.hass.HA_TOKEN', mock_config["hass_token"]):
                            # Test function
                            states = await get_entities()
                            
                            # Assertions
                            assert isinstance(states, list)
                            assert len(states) == 2
                            
                            # Verify API was called correctly
                            mock_client.get.assert_called_once()
                            called_url = mock_client.get.call_args[0][0]
                            assert called_url == f"{mock_config['hass_url']}/api/states"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("entity_id", "canonical_id"), [
        ("light.living_room", "light.living_room"),
        ("Light.Living_Room", "light.living_room"),
        ("binary_sensor.front_door", "binary_sensor.front_door"),
        ("sensor.0x00158d0001a2b3c4_temperature", "sensor.0x00158d0001a2b3c4_temperature"),
        ("media_player.living_room_tv", "media_player.living_room_tv"),
        ("input_boolean.guest_mode", "input_boolean.guest_mode"),
    ])
    async def test_get_entity_state(self, mock_config, entity_id, canonical_id):
        """Test getting a specific entity state."""
        # Mock response data
        mock_state = {"entity_id": canonical_id, "state": "on"}
        
        # Create mock response
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = mock_state
        
        # Create properly awaitable mock
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        
        # Patch the client
        with patch('app.hass.get_client', return_value=mock_client):
            with patch('app.hass.HA_URL', mock_config["hass_url"]):
                with patch('app.hass.HA_TOKEN', mock_config["hass_token"]):
                    # Test function - use_cache parameter has been removed
                    state = await get_entity_state(entity_id)
                    
                    # Assertions
                    assert isinstance(state, dict)
                    assert state["entity_id"] == canonical_id
                    assert state["state"] == "on"
                    
                    # Verify API was called correctly
                    mock_client.get.assert_called_once()
                    called_url = mock_client.get.call_args[0][0]
                    assert called_url == f"{mock_config['hass_url']}/api/states/{canonical_id}"

    @pytest.mark.parametrize("entity_id", [
        "", "..", "%2e%2e", "sensor", "sensor.room.extra", "sensor.room/extra", "sensor.room%20name",
        "sensor.room?flag", "sensor.room#label", "sensor.room name", "sensor.room\n",
        "_sensor.room", "sensor_.room", "binary__sensor.room",
        "sensor._room", "sensor.room_", "sensor.room__name",
    ])
    async def test_get_entity_state_rejects_invalid_identifier(self, entity_id):
        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await get_entity_state(entity_id)

        get_client.assert_not_called()
        assert result == {"error": "Invalid Home Assistant entity ID"}

    @pytest.mark.asyncio
    async def test_call_service(self, mock_config):
        """Test calling a service."""
        domain = "light"
        service = "turn_on"
        data = {"entity_id": "light.living_room", "brightness": 255}
        
        # Create mock response
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {"result": "ok"}
        
        # Create properly awaitable mock
        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        
        # Patch the client
        with patch('app.hass.get_client', return_value=mock_client):
            with patch('app.hass.HA_URL', mock_config["hass_url"]):
                with patch('app.hass.HA_TOKEN', mock_config["hass_token"]):
                        # Test function
                        result = await call_service(domain, service, data)
                        
                        # Assertions
                        assert isinstance(result, dict)
                        assert result["result"] == "ok"
                        
                        # Verify API was called correctly
                        mock_client.post.assert_called_once()
                        called_url = mock_client.post.call_args[0][0]
                        called_data = mock_client.post.call_args[1].get('json')
                        assert called_url == f"{mock_config['hass_url']}/api/services/{domain}/{service}"
                        assert called_data == data

    @pytest.mark.parametrize("field", ["domain", "service"])
    @pytest.mark.parametrize("segment", [
        "", "..", "%2e%2e", "room.extra", "room/extra", "room%20name", "room?flag", "room#label",
        "room name", "room\n", "_room", "room_", "room__name",
    ])
    async def test_call_service_rejects_invalid_identifier(self, field, segment):
        arguments = {"domain": "light", "service": "turn_on"}
        arguments[field] = segment
        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await call_service(**arguments)

        get_client.assert_not_called()
        assert result == [{"error": f"Invalid Home Assistant {field}"}]

    @pytest.mark.parametrize(("domain", "service", "path"), [
        ("light", "turn_on", "light/turn_on"),
        ("light", "turn_off", "light/turn_off"),
        ("light", "toggle", "light/toggle"),
        ("automation", "reload", "automation/reload"),
        ("homeassistant", "restart", "homeassistant/restart"),
        ("fan", "set_percentage", "fan/set_percentage"),
        ("input_number", "set_value", "input_number/set_value"),
        ("INput_Number", "Set_Value", "input_number/set_value"),
    ])
    async def test_call_service_accepts_valid_identifiers(self, mock_get_client, mock_config, domain, service, path):
        mock_get_client.post.return_value.json = MagicMock(return_value=[])

        assert await call_service(domain, service) == []
        mock_get_client.post.assert_awaited_once()
        assert mock_get_client.post.call_args.args[0] == f"{mock_config['hass_url']}/api/services/{path}"

    @pytest.mark.asyncio
    async def test_get_automations(self, mock_config):
        """Test getting automations from the states API."""
        # Mock states response with automation entities
        mock_automation_states = [
            {
                "entity_id": "automation.morning_lights", 
                "state": "on", 
                "attributes": {
                    "friendly_name": "Turn on lights in the morning",
                    "last_triggered": "2025-03-15T07:00:00Z"
                }
            },
            {
                "entity_id": "automation.night_lights",
                "state": "off",
                "attributes": {
                    "friendly_name": "Turn off lights at night"
                }
            }
        ]
        
        # Patch the token to avoid the "No token" error
        with patch('app.hass.HA_TOKEN', mock_config["hass_token"]):
            with patch('app.hass.HA_URL', mock_config["hass_url"]):
                # For get_automations we need to mock the get_entities function
                with patch('app.hass.get_entities', AsyncMock(return_value=mock_automation_states)):
                    # Test function
                    automations = await get_automations()
                    
                    # Assertions
                    assert isinstance(automations, list)
                    assert len(automations) == 2
                    
                    # Verify contents of first automation
                    assert automations[0]["entity_id"] == "automation.morning_lights"
                    assert automations[0]["state"] == "on"
                    assert automations[0]["alias"] == "Turn on lights in the morning"
                    assert automations[0]["last_triggered"] == "2025-03-15T07:00:00Z"
                    
                # Test error response
                with patch('app.hass.get_entities', AsyncMock(return_value={"error": "HTTP error: 404 - Not Found"})):
                    # Test function with error
                    automations = await get_automations()
                    
                    # In our new implementation, it should pass through the error
                    assert isinstance(automations, dict)
                    assert "error" in automations
                    assert "404" in automations["error"]

    @pytest.mark.asyncio
    async def test_get_entity_history(self, mock_config):
        """Test getting entity history."""
        entity_id = "sensor.temperature"
        hours = 24

        # Mock response data for history
        mock_history_data = [
            [
                {
                    "state": "25.0",
                    "last_changed": "2025-06-30T10:00:00.000Z",
                    "attributes": {"unit_of_measurement": "°C"}
                },
                {
                    "state": "26.0",
                    "last_changed": "2025-06-30T11:00:00.000Z",
                    "attributes": {"unit_of_measurement": "°C"}
                }
            ]
        ]

        # Create mock response
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = mock_history_data

        # Create properly awaitable mock
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_response)

        # Patch the client and HA_URL/HA_TOKEN
        with patch('app.hass.get_client', return_value=mock_client):
            with patch('app.hass.HA_URL', mock_config["hass_url"]):
                with patch('app.hass.HA_TOKEN', mock_config["hass_token"]):
                    from app.hass import get_entity_history
                    history = await get_entity_history(entity_id, hours)

                    # Assertions
                    assert isinstance(history, list)
                    assert len(history) == 1  # History API returns list of lists
                    assert len(history[0]) == 2
                    assert history[0][0]["state"] == "25.0"
                    assert history[0][1]["state"] == "26.0"

                    # Verify API was called correctly
                    mock_client.get.assert_called_once()
                    called_url = mock_client.get.call_args[0][0]
                    assert f"{mock_config['hass_url']}/api/history/period/" in called_url
                    assert mock_client.get.call_args[1]["params"]["filter_entity_id"] == entity_id

    def test_handle_api_errors_decorator(self):
        """Test the handle_api_errors decorator."""
        from app.hass import handle_api_errors
        import inspect
        
        # Create a simple test function with a Dict return annotation
        @handle_api_errors
        async def test_dict_function() -> Dict:
            """Test function that returns a dict."""
            return {}
        
        # Create a simple test function with a str return annotation
        @handle_api_errors
        async def test_str_function() -> str:
            """Test function that returns a string."""
            return ""
        
        # Verify that both functions have their return type annotations preserved
        assert "Dict" in str(inspect.signature(test_dict_function).return_annotation)
        assert "str" in str(inspect.signature(test_str_function).return_annotation)
        
        # Verify that both functions have a docstring
        assert test_dict_function.__doc__ == "Test function that returns a dict."
        assert test_str_function.__doc__ == "Test function that returns a string."


async def test_get_automation_traces_orders_mixed_offsets():
    from app import hass

    older = {"run_id": "1", "timestamp": {"start": "2026-05-16T09:00:00+02:00"}}
    newer = {"run_id": "2", "timestamp": {"start": "2026-05-16T08:00:00Z"}}
    with patch("app.ws.call_ws", return_value=[newer, older]):
        assert await hass.get_automation_traces("123") == [newer, older]


async def test_get_automation_traces_empty():
    from app import hass

    with patch("app.ws.call_ws", return_value=[]):
        assert await hass.get_automation_traces("123") == []


async def test_get_automation_trace_redacts_sensitive_values_by_default():
    from app import hass

    trace = {
        "run_id": "abc",
        "config": {
            "alias": "Notify",
            "action": [
                {
                    "service": "rest_command.notify",
                    "data": {
                        "password": "hunter2",
                        "url": "https://example.com/api/webhook/secret-id",
                    },
                }
            ],
        },
        "trace": {
            "action/0": [
                {
                    "result": {"params": {"service_data": {"api_key": "key123"}}},
                    "variables": {"token": "tok456", "message": "hello"},
                }
            ]
        },
    }
    with patch("app.ws.call_ws", return_value=trace):
        redacted = await hass.get_automation_trace("123", "abc")
        raw = await hass.get_automation_trace("123", "abc", redact_sensitive=False)

    action = redacted["config"]["action"][0]["data"]
    assert action["password"] == "***"
    assert action["url"] == "https://example.com/api/webhook/***"
    step = redacted["trace"]["action/0"][0]
    assert step["result"]["params"]["service_data"]["api_key"] == "***"
    assert step["variables"] == {"token": "***", "message": "hello"}
    assert raw == trace


async def test_get_automation_traces_redacts_error_text_by_default():
    from app import hass

    runs = [
        {
            "run_id": "1",
            "timestamp": {"start": "2026-05-16T08:00:00Z"},
            "error": "POST https://example.com/api/webhook/secret-id failed",
        }
    ]
    with patch("app.ws.call_ws", return_value=runs):
        redacted = await hass.get_automation_traces("123")
        raw = await hass.get_automation_traces("123", redact_sensitive=False)

    assert redacted[0]["error"] == "POST https://example.com/api/webhook/*** failed"
    assert raw == runs


class TestSSLContext:
    """The TLS verification layer must support both OS-native trust stores
    (laptop users who installed their CA at the OS level) and explicit
    cert-file overrides (the canonical Docker pattern)."""

    def test_default_uses_truststore_os_native_store(self, monkeypatch):
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        import truststore
        from app.hass import _build_ssl_context

        ctx = _build_ssl_context()
        assert isinstance(ctx, truststore.SSLContext)

    def test_ssl_cert_file_takes_precedence(self, monkeypatch, tmp_path):
        # Build a minimal valid PEM certificate so create_default_context
        # can actually load it. (Self-signed dummy, not used for trust.)
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-ca")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        pem_path = tmp_path / "test-ca.crt"
        pem_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

        monkeypatch.setenv("SSL_CERT_FILE", str(pem_path))

        import ssl
        import truststore
        from app.hass import _build_ssl_context

        ctx = _build_ssl_context()
        # Standard SSLContext loaded from the file, not truststore.
        assert isinstance(ctx, ssl.SSLContext)
        assert not isinstance(ctx, truststore.SSLContext)

class TestCompletenessAndTimezone:
    """Regression tests: completeness callers must not inherit the
    get_entities default limit of 100, and offset datetimes must be
    converted to UTC before being labelled with a trailing Z."""

    def _states_client(self, states):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = states
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        return mock_client

    @pytest.mark.asyncio
    async def test_summarize_domain_counts_beyond_default_limit(self):
        from app.hass import summarize_domain

        states = [
            {"entity_id": f"light.lamp_{i}", "state": "on", "attributes": {}}
            for i in range(150)
        ]
        with patch("app.hass.get_client", return_value=self._states_client(states)):
            with patch("app.hass.get_all_areas", new=AsyncMock(return_value={})):
                summary = await summarize_domain("light")
        assert summary["total_count"] == 150
        assert summary["state_distribution"] == {"on": 150}

    @pytest.mark.asyncio
    async def test_get_automations_beyond_default_limit(self):
        states = [
            {"entity_id": f"automation.auto_{i}", "state": "on", "attributes": {}}
            for i in range(150)
        ]
        with patch("app.hass.get_client", return_value=self._states_client(states)):
            with patch("app.hass.get_all_areas", new=AsyncMock(return_value={})):
                automations = await get_automations()
        assert len(automations) == 150

    def test_parse_iso_dt_converts_offset_to_utc(self):
        from datetime import timezone

        from app.hass import _parse_iso_dt

        dt = _parse_iso_dt("2026-01-15T12:00:00+02:00")
        assert dt.tzinfo == timezone.utc
        assert dt.strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-01-15T10:00:00Z"
        # Naive input is still assumed UTC, unchanged.
        naive = _parse_iso_dt("2026-01-15T12:00:00")
        assert naive.strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-01-15T12:00:00Z"

    @pytest.mark.asyncio
    async def test_all_entities_resource_is_complete(self):
        from app.server import get_all_entities_resource

        states = [
            {"entity_id": f"light.lamp_{i}", "state": "on", "attributes": {}}
            for i in range(150)
        ]
        with patch("app.hass.get_client", return_value=self._states_client(states)):
            with patch("app.hass.get_all_areas", new=AsyncMock(return_value={})):
                text = await get_all_entities_resource()
        assert "Total entities: 150" in text


class TestDomainAndHoursValidation:
    """Regression tests: domain filters are case-insensitive like every
    other domain argument, and non-positive history/statistics windows
    are rejected instead of querying an empty future window."""

    def _states_client(self, states):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = states
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        return mock_client

    @pytest.mark.asyncio
    @pytest.mark.parametrize("domain", ["light", "Light", " LIGHT "])
    async def test_get_entities_domain_filter_is_case_insensitive(self, domain):
        states = [
            {"entity_id": "light.living_room", "state": "on", "attributes": {}},
            {"entity_id": "switch.kitchen", "state": "off", "attributes": {}},
        ]
        with patch("app.hass.get_client", return_value=self._states_client(states)):
            with patch("app.hass.get_all_areas", new=AsyncMock(return_value={})):
                entities = await get_entities(domain=domain)
        assert [e["entity_id"] for e in entities] == ["light.living_room"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("hours", [0, -24])
    async def test_get_entity_history_rejects_non_positive_hours(self, hours):
        from app.hass import get_entity_history

        with patch(
            "app.hass.get_client",
            side_effect=AssertionError("Unexpected HA request"),
        ):
            result = await get_entity_history("light.living_room", hours)
        assert result == {"error": "hours must be positive"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("hours", [0, -1])
    async def test_get_entity_statistics_rejects_non_positive_hours(self, hours):
        from app.hass import get_entity_statistics

        with pytest.raises(ValueError, match="hours must be positive"):
            await get_entity_statistics("sensor.power", hours=hours)
