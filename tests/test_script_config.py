"""Tests for get_script_config (the scripts half of issue #31).

Like get_automation_config, the tool is read-only and redacts sensitive
values by default. A script's config key is its registry unique_id, which
is not always the entity ID suffix: renaming script.turn_off_lights to
script.lights_off leaves the key (and the service name) unchanged, so the
key is resolved through the entity registry, with the suffix as fallback
for scripts the registry does not know.
"""

import copy
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.hass import get_script_config
from app.ws import HassWebSocketError

CONFIG = {
    "alias": "Turn Off Lights",
    "sequence": [
        {
            "action": "light.turn_off",
            "target": {"entity_id": "light.living_room"},
        },
        {
            "action": "rest_command.notify",
            "data": {
                "headers": {"Authorization": "Bearer header-secret"},
                "password": "hunter2",
                "message": "Lights off",
            },
        },
    ],
    "mode": "single",
    "icon": "mdi:lightbulb-off",
}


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


def _state(entity_id="script.turn_off_lights"):
    return {
        "entity_id": entity_id,
        "state": "off",
        "attributes": {"friendly_name": "Turn Off Lights"},
    }


async def _call(client, registry, **kwargs):
    with (
        patch("app.hass.get_client", return_value=client),
        patch("app.ws.call_ws", registry),
    ):
        return await get_script_config(
            kwargs.pop("entity_id", "script.turn_off_lights"), **kwargs
        )


def _registry(unique_id="turn_off_lights"):
    return AsyncMock(return_value={"entity_id": "script.x", "unique_id": unique_id})


@pytest.mark.asyncio
async def test_config_is_redacted_by_default_and_structure_kept():
    client = _client(_response(200, _state()), _response(200, copy.deepcopy(CONFIG)))

    result = await _call(client, _registry())

    assert result["entity_id"] == "script.turn_off_lights"
    assert result["id"] == "turn_off_lights"
    assert result["redacted"] is True
    dumped = json.dumps(result)
    assert "header-secret" not in dumped
    assert "hunter2" not in dumped
    config = result["config"]
    assert config["alias"] == "Turn Off Lights"
    assert config["sequence"][0] == CONFIG["sequence"][0]
    assert config["sequence"][1]["data"]["message"] == "Lights off"
    assert config["mode"] == "single"
    urls = [call.args[0] for call in client.get.call_args_list]
    assert urls[0].endswith("/api/states/script.turn_off_lights")
    assert urls[1].endswith("/api/config/script/config/turn_off_lights")


@pytest.mark.asyncio
async def test_renamed_entity_resolves_config_key_from_registry():
    # script.lights_off was renamed from script.turn_off_lights; the config
    # key stays turn_off_lights, so the suffix would fetch the wrong script
    # (or none).
    client = _client(
        _response(200, _state("script.lights_off")),
        _response(200, copy.deepcopy(CONFIG)),
    )
    registry = _registry("turn_off_lights")

    result = await _call(client, registry, entity_id="script.lights_off")

    registry.assert_awaited_once_with(
        "config/entity_registry/get", entity_id="script.lights_off"
    )
    assert result["id"] == "turn_off_lights"
    urls = [call.args[0] for call in client.get.call_args_list]
    assert urls[1].endswith("/api/config/script/config/turn_off_lights")


@pytest.mark.asyncio
async def test_registry_not_found_falls_back_to_entity_suffix():
    client = _client(_response(200, _state()), _response(200, copy.deepcopy(CONFIG)))
    registry = AsyncMock(
        side_effect=HassWebSocketError("not found", code="not_found")
    )

    result = await _call(client, registry)

    assert result["id"] == "turn_off_lights"
    assert result["config"]["alias"] == "Turn Off Lights"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "side_effect",
    [
        HassWebSocketError("unauthorized", code="unauthorized"),
        HassWebSocketError("unknown error", code="unknown_error"),
        # The message mentioning not_found is not HA answering not_found;
        # only the structured code may trigger the suffix fallback.
        HassWebSocketError("WS request failed: not_found"),
        ConnectionError("websocket unreachable"),
    ],
)
async def test_registry_failure_other_than_not_found_does_not_fall_back(side_effect):
    # A renamed script must never be resolved by guessing the suffix:
    # that key can belong to a different script.
    client = _client(_response(200, _state("script.lights_off")))
    registry = AsyncMock(side_effect=side_effect)

    result = await _call(client, registry, entity_id="script.lights_off")

    assert "error" in result
    assert "config" not in result
    # Only the state lookup ran; the config endpoint was never requested.
    assert client.get.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", [None, {}, {"unique_id": ""}, {"unique_id": None}])
async def test_registry_entry_without_unique_id_is_an_error(entry):
    client = _client(_response(200, _state()))
    registry = AsyncMock(return_value=entry)

    result = await _call(client, registry)

    assert "error" in result
    assert client.get.call_count == 1


@pytest.mark.asyncio
async def test_redaction_can_be_disabled_explicitly():
    client = _client(_response(200, _state()), _response(200, copy.deepcopy(CONFIG)))

    result = await _call(client, _registry(), redact_sensitive=False)

    assert result["redacted"] is False
    assert result["config"] == CONFIG


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entity_id", ["light.living_room", "script", "script.bad/id", ""]
)
async def test_rejects_non_script_entity_without_request(entity_id):
    with patch(
        "app.hass.get_client", side_effect=AssertionError("Unexpected HA request")
    ):
        result = await get_script_config(entity_id)
    assert "error" in result


@pytest.mark.asyncio
async def test_missing_script_is_a_clear_error():
    client = _client(_response(404, {"message": "Entity not found."}))

    result = await _call(client, _registry())

    assert "script.turn_off_lights" in result["error"]
    assert "not found" in result["error"].lower()
    assert client.get.call_count == 1


@pytest.mark.asyncio
async def test_unretrievable_config_is_a_clear_error():
    client = _client(
        _response(200, _state()), _response(404, {"message": "not found"})
    )

    result = await _call(client, _registry())

    assert "config" in result["error"].lower()
    assert "turn_off_lights" in result["error"]


@pytest.mark.asyncio
async def test_non_admin_token_is_a_clear_error():
    client = _client(
        _response(200, _state()), _response(403, {"message": "Unauthorized"})
    )

    result = await _call(client, _registry())

    assert "admin" in result["error"].lower()
