"""Tests for get_automation_config (issue #31).

The tool is read-only and redacts sensitive values by default: an automation
config can embed webhook URLs, bearer tokens and alarm codes, and the result
goes straight into an LLM context.
"""

import copy
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.hass import _redact_sensitive, _scrub_string, get_automation_config

CONFIG = {
    "id": "1700000000000",
    "alias": "Motion Lighting",
    "triggers": [
        {"trigger": "state", "entity_id": "binary_sensor.motion", "to": "on"}
    ],
    "conditions": [],
    "actions": [
        {
            "action": "light.turn_on",
            "target": {"entity_id": "light.living_room"},
            "data": {"brightness": 200},
        },
        {
            "action": "rest_command.notify",
            "data": {
                "url": "https://hooks.example.com/services/notify"
                "?token=query-secret&channel=alerts",
                "headers": {
                    "Authorization": "Bearer header-secret",
                    "Content-Type": "application/json",
                },
                "password": "hunter2",
                "webhook_id": "hook-secret",
                "credentials": {"username": "svc", "password": "cred-secret"},
                "message": "Motion detected",
            },
        },
        {"action": "alarm_control_panel.alarm_disarm", "data": {"code": "1234"}},
    ],
    "variables": {
        "api_key": "key-secret",
        "tokens": ["token-a-secret", "token-b-secret"],
        "room": "living_room",
    },
    "mode": "single",
}

SECRETS = [
    "query-secret",
    "header-secret",
    "hunter2",
    "key-secret",
    '"1234"',
]


def _response(status_code, payload):
    response = MagicMock()
    response.status_code = status_code
    response.json = MagicMock(return_value=payload)
    response.raise_for_status = MagicMock()
    return response


def _client(*responses):
    client = MagicMock()
    client.get = AsyncMock(side_effect=list(responses))
    return client


def _state(automation_id="1700000000000"):
    attributes = {"friendly_name": "Motion Lighting"}
    if automation_id is not None:
        attributes["id"] = automation_id
    return {
        "entity_id": "automation.motion_lighting",
        "state": "on",
        "attributes": attributes,
    }


async def _call(client, **kwargs):
    with patch("app.hass.get_client", return_value=client):
        return await get_automation_config(
            kwargs.pop("entity_id", "automation.motion_lighting"), **kwargs
        )


@pytest.mark.asyncio
async def test_config_is_redacted_by_default_and_structure_kept():
    client = _client(_response(200, _state()), _response(200, copy.deepcopy(CONFIG)))

    result = await _call(client)

    assert result["entity_id"] == "automation.motion_lighting"
    assert result["id"] == "1700000000000"
    assert result["redacted"] is True
    dumped = json.dumps(result)
    for secret in SECRETS:
        assert secret not in dumped
    config = result["config"]
    # Non-sensitive structure and values survive untouched.
    assert config["alias"] == "Motion Lighting"
    assert config["triggers"] == CONFIG["triggers"]
    assert config["actions"][0] == CONFIG["actions"][0]
    assert config["mode"] == "single"
    data = config["actions"][1]["data"]
    assert data["message"] == "Motion detected"
    assert data["headers"]["Content-Type"] == "application/json"
    assert data["headers"]["Authorization"] == "***"
    assert data["password"] == "***"
    assert "channel=alerts" in data["url"]
    assert config["actions"][2]["data"]["code"] == "***"
    assert data["webhook_id"] == "***"
    assert data["credentials"] == {"username": "svc", "password": "***"}
    assert config["variables"] == {
        "api_key": "***",
        "tokens": ["***", "***"],
        "room": "living_room",
    }
    # The editor endpoint is keyed by the configured ID, not the entity ID.
    urls = [call.args[0] for call in client.get.call_args_list]
    assert urls[0].endswith("/api/states/automation.motion_lighting")
    assert urls[1].endswith("/api/config/automation/config/1700000000000")


@pytest.mark.asyncio
async def test_redacts_sensitive_mappings_alarm_keys_and_url_credentials():
    config = {
        "alias": "Alarm",
        "actions": [
            {
                "action": "rest_command.notify",
                "data": {
                    "alarm_code": "9876",
                    "alarm_pin": 4321,
                    "url": "https://example.com/api/webhook/hook-path-secret",
                    "discord_url": "https://discord.com/api/webhooks"
                    "/123456789/discord-token-secret",
                    "slack_url": "https://hooks.slack.com/services"
                    "/T00000000/B00000000/slack-token-secret",
                    "empty_user_url": "https://:url-password-secret"
                    "@example.com/path",
                },
            }
        ],
        "variables": {
            "tokens": {"primary": "map-token-secret", "backup": "map-token-2"},
            "passwords": {"wifi": "map-password-secret"},
            "credentials": {"username": "svc", "password": "cred-secret"},
        },
    }
    client = _client(_response(200, _state()), _response(200, config))

    result = await _call(client)

    dumped = json.dumps(result)
    for secret in [
        "9876",
        "4321",
        "hook-path-secret",
        "discord-token-secret",
        "slack-token-secret",
        "url-password-secret",
        "map-token-secret",
        "map-token-2",
        "map-password-secret",
        "cred-secret",
    ]:
        assert secret not in dumped
    data = result["config"]["actions"][0]["data"]
    assert data["alarm_code"] == "***"
    assert data["alarm_pin"] == "***"
    assert data["url"] == "https://example.com/api/webhook/***"
    assert data["discord_url"] == "https://discord.com/api/webhooks/***"
    assert data["slack_url"] == "https://hooks.slack.com/services/***"
    assert data["empty_user_url"] == "https://***@example.com/path"
    variables = result["config"]["variables"]
    assert variables["tokens"] == {"primary": "***", "backup": "***"}
    assert variables["passwords"] == {"wifi": "***"}
    assert variables["credentials"] == {"username": "svc", "password": "***"}


@pytest.mark.asyncio
async def test_redaction_can_be_disabled_explicitly():
    client = _client(_response(200, _state()), _response(200, copy.deepcopy(CONFIG)))

    result = await _call(client, redact_sensitive=False)

    assert result["redacted"] is False
    assert result["config"] == CONFIG


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entity_id", ["light.living_room", "automation", "automation.bad/id", ""]
)
async def test_rejects_non_automation_entity_without_request(entity_id):
    with patch(
        "app.hass.get_client", side_effect=AssertionError("Unexpected HA request")
    ):
        result = await get_automation_config(entity_id)
    assert "error" in result


@pytest.mark.asyncio
async def test_missing_automation_is_a_clear_error():
    client = _client(_response(404, {"message": "Entity not found."}))

    result = await _call(client)

    assert "automation.motion_lighting" in result["error"]
    assert "not found" in result["error"].lower()


@pytest.mark.asyncio
async def test_automation_without_configured_id_is_a_clear_error():
    client = _client(_response(200, _state(automation_id=None)))

    result = await _call(client)

    assert "id" in result["error"].lower()
    assert client.get.call_count == 1


@pytest.mark.asyncio
async def test_unretrievable_config_is_a_clear_error():
    client = _client(
        _response(200, _state()), _response(404, {"message": "not found"})
    )

    result = await _call(client)

    assert "config" in result["error"].lower()
    assert "1700000000000" in result["error"]


@pytest.mark.asyncio
async def test_non_admin_token_is_a_clear_error():
    client = _client(
        _response(200, _state()), _response(403, {"message": "Unauthorized"})
    )

    result = await _call(client)

    assert "admin" in result["error"].lower()


@pytest.mark.asyncio
async def test_redacts_passphrase_key_material_and_oauth_url_params():
    config = {
        "alias": "Notify",
        "actions": [
            {
                "action": "rest_command.notify",
                "data": {
                    "url": "https://example.com/callback"
                    "?client_secret=client-secret-value&channel=alerts"
                    "#access_token=fragment-token-value",
                    "refresh_url": "https://example.com/refresh"
                    "?refresh_token=refresh-token-value&passphrase=phrase-value",
                    "message": "failed with X-Api-Key: header-key-value",
                },
            }
        ],
        "variables": {
            "passphrase": "wifi-passphrase-value",
            "encryption_key": "encryption-key-value",
            "signing_key": "signing-key-value",
            "room": "living_room",
        },
    }
    client = _client(_response(200, _state()), _response(200, config))

    result = await _call(client)

    dumped = json.dumps(result)
    for secret in [
        "client-secret-value",
        "fragment-token-value",
        "refresh-token-value",
        "phrase-value",
        "header-key-value",
        "wifi-passphrase-value",
        "encryption-key-value",
        "signing-key-value",
    ]:
        assert secret not in dumped
    data = result["config"]["actions"][0]["data"]
    assert "channel=alerts" in data["url"]
    assert result["config"]["variables"]["room"] == "living_room"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "https://example.com/notify?api_key=keyvalue123&channel=alerts",
            "https://example.com/notify?api_key=***&channel=alerts",
        ),
        (
            "https://example.com/notify?api_key=keyvalue123#section",
            "https://example.com/notify?api_key=***#section",
        ),
        (
            "https://example.com/notify?x-api-key=keyvalue123&channel=alerts",
            "https://example.com/notify?x-api-key=***&channel=alerts",
        ),
        ("failed with api_key=keyvalue123", "failed with api_key=***"),
        ("X-Api-Key: keyvalue123", "X-Api-Key: ***"),
        (
            "https://api_key:loginvalue@example.com/notify?channel=alerts",
            "https://***@example.com/notify?channel=alerts",
        ),
        (
            "https://user:loginvalue-api_key=keyvalue123@example.com/notify",
            "https://***@example.com/notify",
        ),
        (
            "https://user:loginvalue-api_key:X@example.com/notify",
            "https://***@example.com/notify",
        ),
    ],
)
def test_scrub_string_api_key_boundaries(value, expected):
    assert _scrub_string(value) == expected


def test_keypad_led_in_a_scene_stays_visible():
    action = {
        "action": "scene.apply",
        "data": {"entities": {"light.master_keypad_led": "on"}},
    }
    assert _redact_sensitive(action) == action


@pytest.mark.parametrize(
    "key",
    [
        "master_key",
        "zigbee_master_key",
        "master_keypad",
        "master_keypad_code",
        "master_keypad_pin",
        "master_keypad_led_code",
        "master_key_master_keypad_led",
    ],
)
def test_master_key_names_stay_redacted(key):
    assert _redact_sensitive({key: "keyvalue123"}) == {key: "***"}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("{% if api_key == none %}", "{% if api_key == none %}"),
        ("api_key=='keyvalue123'", "api_key=***"),
    ],
)
def test_scrub_string_api_key_comparison(value, expected):
    assert _scrub_string(value) == expected
