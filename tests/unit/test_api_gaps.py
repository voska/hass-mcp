"""Unit tests for helpers, calendar events, integrations, Assist pipelines, radio
networks, log levels, themes, energy preferences and HACS repositories."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api import assist, calendars, energy, hacs, helpers, integrations
from app.api import logger as log_levels
from app.core import readonly
from app.core.cache.manager import get_cache_manager
from app.core.websocket import NULL, HassWebSocketError
from app.tools import platform, unified
from app.tools.calendars import delete_calendar_event_tool, update_calendar_event_tool

PIPELINE = {
    "id": "p1",
    "name": "Home",
    "language": "fr",
    "conversation_engine": "conversation.home_assistant",
    "conversation_language": "fr",
    "stt_engine": "stt.cloud",
    "stt_language": "fr-FR",
    "tts_engine": "tts.cloud",
    "tts_language": "fr-FR",
    "tts_voice": None,
    "wake_word_entity": None,
    "wake_word_id": None,
    "prefer_local_intents": False,
}


@pytest.fixture(autouse=True)
async def environment():
    cache = await get_cache_manager()
    await cache.clear()
    with patch("app.core.decorators.HA_TOKEN", "test_token"):
        yield
    await cache.clear()


def _client(status=200, body=None):
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body if body is not None else {}
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    client.delete = AsyncMock(return_value=response)
    return client


class TestHelpers:
    @pytest.mark.asyncio
    async def test_create(self, fake_ws):
        fake_ws.results["input_number/create"] = {"id": "target"}
        config = {"type": "input_number", "name": "Target", "min": 0, "max": 30}
        assert await unified.manage_item("create", "helper", config=config) == {"id": "target"}
        assert fake_ws.sent("input_number/create") == [{"name": "Target", "min": 0, "max": 30}]
        assert "helper type" in (await helpers.create_helper("light", {"name": "x"}))["error"]
        assert "name" in (await helpers.create_helper("timer", {}))["error"]

    @pytest.mark.asyncio
    async def test_update_and_delete_use_the_storage_id(self, fake_ws):
        fake_ws.results["config/entity_registry/get"] = {"unique_id": "guest"}
        fake_ws.results["input_boolean/update"] = {"id": "guest"}
        fake_ws.results["input_boolean/delete"] = None
        await unified.manage_item(
            "update", "helper", "input_boolean.guest_mode", {"name": "Guests"}
        )
        assert fake_ws.sent("input_boolean/update") == [
            {"input_boolean_id": "guest", "name": "Guests"}
        ]
        result = await unified.manage_item("delete", "helper", "input_boolean.guest_mode")
        assert result == {"status": "deleted", "helper_id": "input_boolean.guest_mode"}
        assert fake_ws.sent("input_boolean/delete") == [{"input_boolean_id": "guest"}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", ["type", "id", "timeout", "wait_event", "input_boolean_id"])
    async def test_reserved_names_cannot_be_smuggled_in_a_configuration(self, fake_ws, key):
        """A "type" field would replace the command sent to Home Assistant."""
        fake_ws.results["config/entity_registry/get"] = {"unique_id": "guest"}
        created = await helpers.create_helper("input_boolean", {"name": "x", key: "evil/cmd"})
        updated = await helpers.update_helper_config("input_boolean.guest", {key: "evil/cmd"})
        assert "cannot be set" in created["error"]
        assert "cannot be set" in updated["error"]
        assert fake_ws.sent("input_boolean/create") == []
        assert fake_ws.sent("input_boolean/update") == []

    @pytest.mark.asyncio
    async def test_yaml_helpers_and_other_entities_are_refused(self, fake_ws):
        fake_ws.results["config/entity_registry/get"] = HassWebSocketError("Entity not found")
        assert "YAML helpers" in (await helpers.delete_helper("input_boolean.yaml_one"))["error"]
        assert "helper_id must be" in (await helpers.delete_helper("light.lamp"))["error"]
        fake_ws.results["config/entity_registry/get"] = {"unique_id": "guest"}
        missing = await helpers.update_helper_config("input_boolean.guest_mode", {})
        assert "config is required" in missing["error"]


class TestCalendarEvents:
    @pytest.mark.asyncio
    async def test_delete(self, fake_ws):
        fake_ws.results["calendar/event/delete"] = None
        result = await delete_calendar_event_tool("calendar.family", "u1")
        assert result == {"status": "deleted", "entity_id": "calendar.family", "uid": "u1"}
        await delete_calendar_event_tool("calendar.family", "u1", "20261210", "THISANDFUTURE")
        assert fake_ws.sent("calendar/event/delete")[1] == {
            "entity_id": "calendar.family",
            "uid": "u1",
            "recurrence_id": "20261210",
            "recurrence_range": "THISANDFUTURE",
        }

    @pytest.mark.asyncio
    async def test_validation(self, fake_ws):
        assert "calendar entity" in (await calendars.delete_calendar_event("light.x", "u"))["error"]
        assert "uid" in (await calendars.delete_calendar_event("calendar.x", ""))["error"]
        bad = await calendars.delete_calendar_event("calendar.x", "u", recurrence_range="ALL")
        assert "recurrence_range" in bad["error"]
        assert "summary" in (await calendars.update_calendar_event("calendar.x", "u", {}))["error"]
        assert fake_ws.calls == []

    @pytest.mark.asyncio
    async def test_update(self, fake_ws):
        fake_ws.results["calendar/event/update"] = None
        event = {
            "summary": "Dentist",
            "dtstart": "2026-12-10T09:00:00",
            "dtend": "2026-12-10T10:00:00",
        }
        result = await update_calendar_event_tool("calendar.family", "u1", event)
        assert result["status"] == "updated"
        assert fake_ws.sent("calendar/event/update")[0]["event"] == event


class TestIntegrations:
    @pytest.mark.asyncio
    async def test_enable_and_disable(self, fake_ws):
        fake_ws.results["config_entries/disable"] = {"require_restart": False}
        result = await unified.manage_item("disable", "integration", "abc123")
        assert result == {"status": "disabled", "entry_id": "abc123", "require_restart": False}
        await unified.manage_item("enable", "integration", "abc123")
        assert fake_ws.sent("config_entries/disable") == [
            {"entry_id": "abc123", "disabled_by": "user"},
            {"entry_id": "abc123", "disabled_by": NULL},
        ]

    @pytest.mark.asyncio
    async def test_reload_and_delete(self, fake_ws):
        client = _client(body={"require_restart": False})
        with patch("app.api.integrations.get_client", AsyncMock(return_value=client)):
            reloaded = await unified.manage_item("reload", "integration", "abc123")
            deleted = await unified.manage_item("delete", "integration", "abc123")
        assert reloaded["status"] == "reloaded"
        assert client.post.call_args.args[0].endswith("/config_entries/entry/abc123/reload")
        assert deleted["status"] == "deleted"
        assert client.delete.call_args.args[0].endswith("/config_entries/entry/abc123")

    @pytest.mark.asyncio
    async def test_unknown_entry_and_bad_ids(self, fake_ws):
        with patch("app.api.integrations.get_client", AsyncMock(return_value=_client(404))):
            assert "not found" in (await integrations.delete_integration("abc123"))["error"]
            assert "not found" in (await integrations.reload_integration("abc123"))["error"]
        client = _client()
        with patch("app.api.integrations.get_client", AsyncMock(return_value=client)):
            for entry_id in ("", "../core", "a/b", "x?y=1"):
                assert "entry_id" in (await integrations.delete_integration(entry_id))["error"]
                assert "entry_id" in (await integrations.reload_integration(entry_id))["error"]
                assert (
                    "entry_id"
                    in (await integrations.set_integration_enabled(entry_id, False))["error"]
                )
        client.delete.assert_not_called()
        client.post.assert_not_called()
        assert "required" in (await unified.manage_item("reload", "integration"))["error"]


class TestAssistPipelines:
    @pytest.mark.asyncio
    async def test_list_marks_the_preferred_one(self, fake_ws):
        other = {**PIPELINE, "id": "p2"}
        fake_ws.results["assist_pipeline/pipeline/list"] = {
            "pipelines": [PIPELINE, other],
            "preferred_pipeline": "p2",
        }
        result = await unified.list_items("assist_pipeline")
        assert [(p["id"], p["preferred"]) for p in result] == [("p1", False), ("p2", True)]

    @pytest.mark.asyncio
    async def test_update_keeps_the_other_fields(self, fake_ws):
        fake_ws.results["assist_pipeline/pipeline/get"] = PIPELINE
        fake_ws.results["assist_pipeline/pipeline/update"] = PIPELINE
        await unified.manage_item("update", "assist_pipeline", "p1", {"tts_voice": "DeniseNeural"})
        sent = fake_ws.sent("assist_pipeline/pipeline/update")[0]
        assert sent["pipeline_id"] == "p1"
        assert sent["tts_voice"] == "DeniseNeural"
        assert sent["stt_engine"] == "stt.cloud"
        assert sent["wake_word_id"] is NULL
        assert "id" not in sent
        assert "unknown" in (await assist.update_pipeline("p1", {"voice": "x"}))["error"]

    @pytest.mark.asyncio
    async def test_create_delete_and_prefer(self, fake_ws):
        fake_ws.results["assist_pipeline/pipeline/create"] = PIPELINE
        fake_ws.results["assist_pipeline/pipeline/delete"] = None
        fake_ws.results["assist_pipeline/pipeline/set_preferred"] = None
        assert "Missing" in (await assist.create_pipeline({"name": "x"}))["error"]
        config = {
            "name": "EN",
            "language": "en",
            "conversation_engine": "conversation.home_assistant",
        }
        await unified.manage_item("create", "assist_pipeline", config=config)
        sent = fake_ws.sent("assist_pipeline/pipeline/create")[0]
        assert sent["conversation_language"] == "en"
        assert sent["stt_engine"] is NULL
        assert sent["prefer_local_intents"] is False
        assert (await unified.manage_item("activate", "assist_pipeline", "p1"))[
            "status"
        ] == "preferred"
        assert (await unified.manage_item("delete", "assist_pipeline", "p1"))["status"] == "deleted"


class TestRadios:
    ENTRIES = [
        {"entry_id": "z1", "domain": "zwave_js", "state": "loaded"},
        {"entry_id": "h1", "domain": "zha", "state": "loaded"},
        {"entry_id": "m1", "domain": "mqtt", "state": "loaded"},
    ]

    @pytest.fixture
    def ws(self, fake_ws):
        fake_ws.results["config_entries/get"] = self.ENTRIES
        fake_ws.results["zha/network/settings"] = {"settings": {"network_info": {"channel": 15}}}
        fake_ws.results["zha/devices"] = [
            {"ieee": "a", "name": "Bulb", "available": True, "lqi": 200, "signature": {"x": 1}},
            {"ieee": "b", "name": "Plug", "user_given_name": "Heater", "available": False},
        ]
        fake_ws.results["zwave_js/network_status"] = {
            "client": {"state": "connected"},
            "controller": {
                "home_id": 1,
                "supported_function_types": [1, 2],
                "nodes": [
                    {"node_id": 1, "ready": True, "status": 4},
                    {"node_id": 7, "ready": False, "status": 3},
                ],
            },
        }
        fake_ws.results["thread/list_datasets"] = HassWebSocketError("Unknown command.")
        fake_ws.results["otbr/info"] = HassWebSocketError("Unknown command.")
        return fake_ws

    @pytest.mark.asyncio
    async def test_every_configured_network(self, ws):
        result = await unified.get_system_info("radios")
        assert set(result) == {"zha", "zwave_js"}
        assert result["zha"]["device_count"] == 2
        assert result["zha"]["unavailable"] == ["Heater"]
        assert "devices" not in result["zha"]
        network = result["zwave_js"]["networks"][0]
        assert network["node_count"] == 2
        assert network["not_ready"] == [7]
        assert network["dead"] == [7]
        assert "nodes" not in network["controller"]
        assert ws.sent("zwave_js/network_status") == [{"entry_id": "z1"}]

    @pytest.mark.asyncio
    async def test_network_keys_are_never_returned(self, ws):
        ws.results["config_entries/get"] = [
            *self.ENTRIES,
            {"entry_id": "o1", "domain": "otbr", "state": "loaded"},
        ]
        ws.results["zha/network/settings"] = {
            "settings": {
                "network_info": {
                    "channel": 15,
                    "pan_id": "1A2B",
                    "network_key": {"key": "SECRETKEY", "seq": 0},
                    "tc_link_key": {"key": "SECRETKEY"},
                    "key_table": [{"key": "SECRETKEY"}],
                },
                "node_info": {"ieee": "00:11"},
            }
        }
        ws.results["thread/list_datasets"] = {
            "datasets": [{"network_name": "home", "channel": 25, "pskc": "SECRETKEY"}]
        }
        ws.results["otbr/info"] = {
            "x": {"active_dataset_tlvs": "SECRETKEY", "channel": 25, "border_agent_id": "ab"}
        }
        result = await platform.get_radio_info(include_devices=True)
        assert "SECRETKEY" not in str(result)
        info = result["zha"]["network"]["settings"]["network_info"]
        assert info == {"channel": 15, "pan_id": "1A2B"}
        assert result["thread"]["datasets"]["datasets"] == [{"network_name": "home", "channel": 25}]
        assert result["thread"]["border_routers"]["x"] == {"channel": 25, "border_agent_id": "ab"}

    @pytest.mark.asyncio
    async def test_devices_on_request(self, ws):
        result = await platform.get_radio_info("zha", include_devices=True)
        assert result["zha"]["devices"][0]["lqi"] == 200
        assert "signature" not in result["zha"]["devices"][0]
        zwave = await platform.get_radio_info("zwave_js", include_devices=True)
        assert len(zwave["zwave_js"]["networks"][0]["nodes"]) == 2

    @pytest.mark.asyncio
    async def test_not_configured_not_loaded_and_invalid(self, ws):
        assert "must be one of" in (await platform.get_radio_info("lora"))["error"]
        ws.results["config_entries/get"] = [
            {"entry_id": "h1", "domain": "zha", "state": "not_loaded"}
        ]
        assert "not configured" in (await platform.get_radio_info("zwave_js"))["error"]
        result = await platform.get_radio_info("zha")
        assert "not loaded" in result["zha"]["error"]
        assert ws.sent("zha/devices") == []


class TestLoggerAndThemes:
    @pytest.mark.asyncio
    async def test_levels(self, fake_ws):
        fake_ws.results["logger/log_info"] = [
            {"domain": "mqtt", "level": 10},
            {"domain": "hue", "level": 30},
            {"domain": "zha", "level": 30},
        ]
        result = await unified.get_system_info("log_levels")
        assert result == {
            "default_level": "WARNING",
            "by_level": {"DEBUG": 1, "WARNING": 2},
            "count": 1,
            "levels": {"mqtt": "DEBUG"},
        }
        assert (await log_levels.get_log_levels(only_changed=False))["count"] == 3

    @pytest.mark.asyncio
    async def test_set_level(self):
        with patch("app.api.logger.call_service", AsyncMock(return_value=[])) as call:
            result = await platform.set_log_level("mqtt", "DEBUG")
            await platform.set_log_level("custom_components.foo", "info")
        assert result == {
            "status": "set",
            "logger": "homeassistant.components.mqtt",
            "level": "debug",
        }
        assert [c.args[2] for c in call.call_args_list] == [
            {"homeassistant.components.mqtt": "debug"},
            {"custom_components.foo": "info"},
        ]
        assert "level must be" in (await platform.set_log_level("mqtt", "loud"))["error"]
        assert "logger_name" in (await platform.set_log_level("a b", "debug"))["error"]

    @pytest.mark.asyncio
    async def test_themes(self, fake_ws):
        fake_ws.results["frontend/get_themes"] = {
            "themes": {"nord": {}, "dark": {}},
            "default_theme": "default",
        }
        assert await unified.get_system_info("themes") == {
            "themes": ["dark", "nord"],
            "default_theme": "default",
            "default_dark_theme": None,
        }


class TestEnergyAndHacs:
    @pytest.mark.asyncio
    async def test_save_energy_preferences(self, fake_ws):
        fake_ws.results["energy/save_prefs"] = {"device_consumption": []}
        prefs = {"device_consumption": [{"stat_consumption": "sensor.plug_energy"}]}
        await unified.manage_item("update", "energy", config=prefs)
        assert fake_ws.sent("energy/save_prefs") == [prefs]
        assert "unknown" in (await energy.save_energy_preferences({"sources": []}))["error"]
        assert "error" in await energy.save_energy_preferences({})
        assert "list" in (await energy.save_energy_preferences({"energy_sources": {}}))["error"]

    @pytest.mark.asyncio
    async def test_hacs_repositories(self, fake_ws):
        fake_ws.results["hacs/repositories/add"] = None
        fake_ws.results["hacs/repository/remove"] = None
        result = await platform.manage_hacs(
            "add_repository", "https://github.com/owner/card.git", category="plugin"
        )
        assert result == {"status": "added", "repository": "owner/card", "category": "plugin"}
        assert fake_ws.sent("hacs/repositories/add") == [
            {"repository": "owner/card", "category": "plugin"}
        ]
        assert (
            "category is required" in (await platform.manage_hacs("add_repository", "a/b"))["error"]
        )
        assert (
            "owner/name" in (await hacs.add_repository("https://evil.example/x", "plugin"))["error"]
        )
        assert "category must be" in (await hacs.add_repository("a/b", "virus"))["error"]
        assert (await platform.manage_hacs("remove_repository", "12"))["status"] == "removed"


class TestReadOnlyGuard:
    @pytest.mark.parametrize(
        "command",
        [
            "logger/log_info",
            "zha/devices",
            "zha/network/settings",
            "zwave_js/network_status",
            "thread/list_datasets",
            "assist_pipeline/pipeline/list",
            "frontend/get_themes",
        ],
    )
    def test_reads(self, command):
        assert readonly.is_safe_ws_command({"type": command})

    @pytest.mark.parametrize(
        "command",
        [
            "input_boolean/create",
            "input_number/update",
            "timer/delete",
            "calendar/event/delete",
            "calendar/event/update",
            "config_entries/disable",
            "assist_pipeline/pipeline/create",
            "assist_pipeline/pipeline/update",
            "assist_pipeline/pipeline/delete",
            "assist_pipeline/pipeline/set_preferred",
            "energy/save_prefs",
            "hacs/repositories/add",
            "hacs/repository/remove",
            "zha/devices/permit",
            "zwave_js/remove_node",
        ],
    )
    def test_writes(self, command):
        assert not readonly.is_safe_ws_command({"type": command})

    def test_http_writes(self):
        base = "http://ha:8123/api/config/config_entries/entry/abc"
        assert not readonly.is_safe_http_request("DELETE", base)
        assert not readonly.is_safe_http_request("POST", f"{base}/reload")
        assert not readonly.is_safe_http_request(
            "POST", "http://ha:8123/api/services/logger/set_level"
        )
