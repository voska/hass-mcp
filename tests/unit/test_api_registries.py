"""Unit tests for the registries reached through the WebSocket API.

Areas, floors, labels, zones, devices, entities, tags, blueprints and traces.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.api import (
    areas,
    blueprints,
    devices,
    entity_registry,
    floors,
    labels,
    system,
    tags,
    traces,
    zones,
)
from app.core.cache.manager import get_cache_manager
from app.core.readonly import ReadOnlyError
from app.core.websocket import NULL, HassWebSocketError
from app.tools import unified
from app.tools.traces import get_traces

ENTITIES = [
    {"entity_id": "light.lamp", "area_id": "office", "device_id": "dev1", "labels": ["eco"]},
    {"entity_id": "sensor.power", "area_id": None, "device_id": "dev1", "labels": []},
    {"entity_id": "sensor.other", "area_id": "kitchen", "device_id": "dev1", "labels": []},
    {"entity_id": "switch.fan", "area_id": None, "device_id": "dev2", "labels": []},
    {"entity_id": "sensor.lonely", "area_id": None, "device_id": None, "labels": []},
]
DEVICES = [
    {
        "id": "dev1",
        "name": "Desk",
        "area_id": "office",
        "labels": [],
        "manufacturer": "Acme",
        "model": "D1",
        "identifiers": [["hue", "abc"]],
        "config_entries": ["entry1"],
        "disabled_by": None,
    },
    {
        "id": "dev2",
        "name": "Fan",
        "area_id": "kitchen",
        "labels": ["eco"],
        "manufacturer": "Acme",
        "model": None,
        "identifiers": [["zha", "def"]],
        "config_entries": ["entry2", "entry3"],
        "disabled_by": "user",
    },
]
AREAS = [
    {"area_id": "office", "name": "Office", "floor_id": "first"},
    {"area_id": "kitchen", "name": "Kitchen", "floor_id": "ground"},
]


@pytest.fixture(autouse=True)
async def environment():
    """A token for the error decorator and an empty cache around each test."""
    cache = await get_cache_manager()
    await cache.clear()
    with patch("app.core.decorators.HA_TOKEN", "test_token"):
        yield
    await cache.clear()


@pytest.fixture
def ws(fake_ws):
    fake_ws.results.update(
        {
            "config/entity_registry/list": ENTITIES,
            "config/device_registry/list": DEVICES,
            "config/area_registry/list": AREAS,
        }
    )
    return fake_ws


class TestAreas:
    @pytest.mark.asyncio
    async def test_list(self, ws):
        assert await areas.get_areas() == AREAS

    @pytest.mark.asyncio
    async def test_entities_come_from_the_entity_or_its_device(self, ws):
        states = [{"entity_id": e["entity_id"], "state": "on"} for e in ENTITIES]
        with patch("app.api.areas.get_entities", AsyncMock(return_value=states)) as listing:
            result = await areas.get_area_entities("office")
            # Every state must be searched, not the first 100.
            assert listing.call_args.kwargs == {"lean": True, "limit": 0}
            # sensor.other is on the same device but assigned to another area.
            assert [e["entity_id"] for e in result] == ["light.lamp", "sensor.power"]
            assert await areas.get_area_entities("garage") == []

    @pytest.mark.asyncio
    async def test_create_sends_only_given_fields(self, ws):
        ws.results["config/area_registry/create"] = {"area_id": "garage", "name": "Garage"}
        result = await areas.create_area("Garage", floor_id="ground", labels=["eco"])
        assert result["area_id"] == "garage"
        assert ws.sent("config/area_registry/create") == [
            {"name": "Garage", "floor_id": "ground", "labels": ["eco"]}
        ]

    @pytest.mark.asyncio
    async def test_update(self, ws):
        ws.results["config/area_registry/update"] = {"area_id": "office", "name": "Study"}
        assert (await areas.update_area("office", name="Study"))["name"] == "Study"
        assert ws.sent("config/area_registry/update") == [{"area_id": "office", "name": "Study"}]
        assert "At least one field" in (await areas.update_area("office"))["error"]

    @pytest.mark.asyncio
    async def test_update_with_empty_floor_clears_it(self, ws):
        ws.results["config/area_registry/update"] = {}
        await areas.update_area("office", floor_id="")
        assert ws.sent("config/area_registry/update")[0]["floor_id"] is NULL

    @pytest.mark.asyncio
    async def test_delete(self, ws):
        ws.results["config/area_registry/delete"] = None
        assert await areas.delete_area("office") == {"status": "deleted", "area_id": "office"}
        assert ws.sent("config/area_registry/delete") == [{"area_id": "office"}]

    @pytest.mark.asyncio
    async def test_summary_counts_entities_by_domain(self, ws):
        summary = await areas.get_area_summary()
        assert summary["total_areas"] == 2
        assert summary["areas"]["office"] == {
            "name": "Office",
            "floor_id": "first",
            "entity_count": 2,
            "domain_counts": {"light": 1, "sensor": 1},
        }
        assert summary["areas"]["kitchen"]["domain_counts"] == {"sensor": 1, "switch": 1}

    @pytest.mark.asyncio
    async def test_errors_are_returned_in_the_declared_shape(self, ws):
        ws.results["config/area_registry/list"] = HassWebSocketError("ws down")
        assert await areas.get_areas() == [{"error": "ws down"}]
        assert await areas.get_area_summary() == {"error": "ws down"}
        ws.results["config/area_registry/create"] = ReadOnlyError("read-only")
        assert await areas.create_area("X") == {"error": "read-only"}


class TestFloorsAndLabels:
    @pytest.mark.asyncio
    async def test_floors(self, ws):
        ws.results["config/floor_registry/list"] = [{"floor_id": "first", "name": "First"}]
        assert (await floors.get_floor("first"))["name"] == "First"
        assert await floors.get_floor("attic") is None
        assert await floors.get_areas_on_floor("first") == [
            {"area_id": "office", "name": "Office", "floor_id": "first"}
        ]

    @pytest.mark.asyncio
    async def test_floor_writes(self, ws):
        ws.results.update(
            {
                "config/floor_registry/create": {"floor_id": "attic"},
                "config/floor_registry/update": {"floor_id": "attic", "level": 2},
                "config/floor_registry/delete": None,
            }
        )
        await floors.create_floor("Attic", level=2)
        assert ws.sent("config/floor_registry/create") == [
            {"name": "Attic", "level": 2, "icon": None, "aliases": None}
        ]
        await floors.update_floor("attic", {"level": 2, "bogus": 1})
        assert ws.sent("config/floor_registry/update") == [{"floor_id": "attic", "level": 2}]
        assert "At least one field" in (await floors.update_floor("attic", {"bogus": 1}))["error"]
        assert (await floors.delete_floor("attic"))["status"] == "deleted"

    @pytest.mark.asyncio
    async def test_labels(self, ws):
        ws.results["config/label_registry/list"] = [{"label_id": "eco", "name": "Eco"}]
        assert (await labels.get_label("eco"))["name"] == "Eco"
        assert await labels.get_label("none") is None
        found = await labels.get_entities_with_label("eco")
        assert [(e["entity_id"], e["via"]) for e in found] == [
            ("light.lamp", "entity"),
            ("switch.fan", "device"),
        ]

    @pytest.mark.asyncio
    async def test_label_writes(self, ws):
        ws.results.update(
            {
                "config/label_registry/create": {"label_id": "new"},
                "config/label_registry/update": {"label_id": "new", "color": "red"},
                "config/label_registry/delete": None,
            }
        )
        await labels.create_label("New", color="blue")
        assert ws.sent("config/label_registry/create")[0]["color"] == "blue"
        await labels.update_label("new", {"color": "red"})
        assert ws.sent("config/label_registry/update") == [{"label_id": "new", "color": "red"}]
        assert "At least one field" in (await labels.update_label("new", {}))["error"]
        assert (await labels.delete_label("new"))["label_id"] == "new"


class TestZones:
    @pytest.mark.asyncio
    async def test_list_exposes_zone_id(self, ws):
        ws.results["zone/list"] = [{"id": "work", "name": "Work"}]
        assert await zones.list_zones() == [{"zone_id": "work", "id": "work", "name": "Work"}]

    @pytest.mark.asyncio
    async def test_create_validates_before_sending(self, ws):
        ws.results["zone/create"] = {"id": "work", "name": "Work"}
        assert "Latitude" in (await zones.create_zone("W", 91, 0, 10))["error"]
        assert "Longitude" in (await zones.create_zone("W", 0, 181, 10))["error"]
        assert "Radius" in (await zones.create_zone("W", 0, 0, 0))["error"]
        assert ws.sent("zone/create") == []
        created = await zones.create_zone("Work", 50.6, 3.1, 100, "mdi:briefcase")
        assert created["zone_id"] == "work"
        assert ws.sent("zone/create")[0] == {
            "name": "Work",
            "latitude": 50.6,
            "longitude": 3.1,
            "radius": 100,
            "passive": False,
            "icon": "mdi:briefcase",
        }

    @pytest.mark.asyncio
    async def test_update_and_delete(self, ws):
        ws.results.update({"zone/update": {"id": "work", "radius": 50}, "zone/delete": None})
        await zones.update_zone("work", radius=50, passive=True)
        assert ws.sent("zone/update") == [{"zone_id": "work", "radius": 50, "passive": True}]
        assert "At least one field" in (await zones.update_zone("work"))["error"]
        assert "Radius" in (await zones.update_zone("work", radius=-1))["error"]
        assert await zones.delete_zone("work") == {"status": "deleted", "zone_id": "work"}


class TestDevices:
    @pytest.mark.asyncio
    async def test_list_and_filter_by_integration(self, ws):
        assert len(await devices.get_devices()) == 2
        assert [d["id"] for d in await devices.get_devices("zha")] == ["dev2"]

    @pytest.mark.asyncio
    async def test_details_include_entities(self, ws):
        details = await devices.get_device_details("dev1")
        assert details["entities"] == ["light.lamp", "sensor.power", "sensor.other"]
        assert "not found" in (await devices.get_device_details("nope"))["error"]

    @pytest.mark.asyncio
    async def test_device_entities(self, ws):
        state = AsyncMock(side_effect=lambda entity_id, lean: {"entity_id": entity_id})
        with patch("app.api.devices.get_entity_state", state):
            result = await devices.get_device_entities("dev2")
        assert result == [{"entity_id": "switch.fan"}]
        assert "not found" in (await devices.get_device_entities("nope"))[0]["error"]

    @pytest.mark.asyncio
    async def test_statistics(self, ws):
        stats = await devices.get_device_statistics()
        assert stats["total_devices"] == 2
        assert stats["by_manufacturer"] == {"Acme": 2}
        assert stats["by_model"] == {"D1": 1, "Unknown": 1}
        assert stats["by_integration"] == {"hue": 1, "zha": 1}
        assert stats["disabled_devices"] == 1


class TestEntityRegistry:
    @pytest.mark.asyncio
    async def test_get(self, ws):
        ws.results["config/entity_registry/get"] = {"entity_id": "light.lamp"}
        assert await entity_registry.get_entity_registry_entry("light.lamp") == {
            "entity_id": "light.lamp"
        }

    @pytest.mark.asyncio
    async def test_update_sends_null_to_clear_a_field(self, ws):
        ws.results["config/entity_registry/update"] = {"entity_entry": {"entity_id": "light.x"}}
        result = await entity_registry.update_entity(
            "light.lamp", {"new_entity_id": "light.x", "area_id": None}
        )
        assert result == {"entity_id": "light.x"}
        sent = ws.sent("config/entity_registry/update")[0]
        assert sent["entity_id"] == "light.lamp"
        assert sent["new_entity_id"] == "light.x"
        assert sent["area_id"] is NULL

    @pytest.mark.asyncio
    async def test_update_rejects_unknown_fields_and_empty_changes(self, ws):
        error = (await entity_registry.update_entity("light.lamp", {"platform": "x"}))["error"]
        assert "Unsupported fields: platform" in error
        assert "No changes" in (await entity_registry.update_entity("light.lamp", {}))["error"]
        assert "No changes" in (await entity_registry.update_device("dev1", {}))["error"]
        assert (
            "Unsupported" in (await entity_registry.update_device("dev1", {"model": "x"}))["error"]
        )
        assert ws.sent("config/entity_registry/update") == []

    @pytest.mark.asyncio
    async def test_remove_entity_and_update_device(self, ws):
        ws.results.update(
            {
                "config/entity_registry/remove": None,
                "config/device_registry/update": {"id": "dev1", "area_id": "kitchen"},
            }
        )
        assert (await entity_registry.remove_entity("light.lamp"))["status"] == "removed"
        updated = await entity_registry.update_device("dev1", {"area_id": "kitchen"})
        assert updated["area_id"] == "kitchen"
        assert ws.sent("config/device_registry/update") == [
            {"device_id": "dev1", "area_id": "kitchen"}
        ]

    @pytest.mark.asyncio
    async def test_remove_device_needs_an_unambiguous_config_entry(self, ws):
        ws.results["config/device_registry/remove_config_entry"] = None
        removed = await entity_registry.remove_device("dev1")
        assert removed["config_entry_id"] == "entry1"
        assert "2 config entries" in (await entity_registry.remove_device("dev2"))["error"]
        assert "not found" in (await entity_registry.remove_device("nope"))["error"]
        await entity_registry.remove_device("dev2", "entry3")
        assert ws.sent("config/device_registry/remove_config_entry")[-1] == {
            "device_id": "dev2",
            "config_entry_id": "entry3",
        }


class TestTags:
    @pytest.mark.asyncio
    async def test_tags(self, ws):
        ws.results.update(
            {
                "tag/list": [{"id": "abc", "name": "Door"}],
                "tag/create": {"id": "new", "name": "New"},
                "tag/delete": None,
            }
        )
        assert await tags.list_tags() == [{"tag_id": "abc", "id": "abc", "name": "Door"}]
        assert (await tags.create_tag("new", "New"))["tag_id"] == "new"
        assert ws.sent("tag/create") == [{"tag_id": "new", "name": "New"}]
        assert await tags.delete_tag("new") == {"status": "deleted", "tag_id": "new"}


class TestBlueprints:
    LISTING = {
        "homeassistant/motion_light.yaml": {
            "metadata": {
                "name": "Motion light",
                "description": "Turn on a light",
                "domain": "automation",
                "input": {"motion_entity": {"name": "Motion"}},
            }
        },
        "broken.yaml": {"error": "Invalid blueprint"},
    }

    @pytest.fixture
    def bp(self, ws):
        ws.results["blueprint/list"] = lambda domain: (
            self.LISTING if domain == "automation" else {}
        )
        return ws

    @pytest.mark.asyncio
    async def test_list_all_domains_and_one(self, bp):
        found = await blueprints.list_blueprints()
        assert [b["path"] for b in found] == ["homeassistant/motion_light.yaml", "broken.yaml"]
        assert found[0]["name"] == "Motion light"
        assert found[1]["error"] == "Invalid blueprint"
        assert [c["domain"] for c in bp.sent("blueprint/list")] == [
            "automation",
            "script",
            "template",
        ]
        assert await blueprints.list_blueprints("script") == []

    @pytest.mark.asyncio
    async def test_get_by_path_with_or_without_domain(self, bp):
        path = "homeassistant/motion_light.yaml"
        assert (await blueprints.get_blueprint(path))["name"] == "Motion light"
        assert (await blueprints.get_blueprint(f"automation/{path}"))["name"] == "Motion light"
        assert (await blueprints.get_blueprint(path, "automation"))["input"]
        assert "not found" in (await blueprints.get_blueprint("nope.yaml"))["error"]

    @pytest.mark.asyncio
    async def test_import_saves_a_new_blueprint(self, bp):
        bp.results["blueprint/import"] = {
            "suggested_filename": "author/motion",
            "raw_data": "blueprint: ...",
            "blueprint": {"metadata": {"name": "Motion", "domain": "automation"}},
            "validation_errors": None,
            "exists": False,
        }
        bp.results["blueprint/save"] = None
        result = await blueprints.import_blueprint("https://github.com/a/b/blob/main/bp.yaml")
        assert result["status"] == "imported"
        assert result["path"] == "author/motion.yaml"
        assert bp.sent("blueprint/save") == [
            {
                "domain": "automation",
                "path": "author/motion.yaml",
                "yaml": "blueprint: ...",
                "source_url": "https://github.com/a/b/blob/main/bp.yaml",
            }
        ]

    @pytest.mark.asyncio
    async def test_import_does_not_overwrite_or_save_invalid(self, bp):
        bp.results["blueprint/import"] = {
            "suggested_filename": "author/motion.yaml",
            "blueprint": {"metadata": {"domain": "script"}},
            "exists": True,
        }
        url = "https://gist.github.com/a/b"
        assert (await blueprints.import_blueprint(url))["status"] == "already_installed"
        bp.results["blueprint/import"] = {"validation_errors": ["bad input"], "blueprint": {}}
        assert "not valid" in (await blueprints.import_blueprint(url))["error"]
        assert bp.sent("blueprint/save") == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "url",
        [
            "http://github.com/a/b/blob/main/bp.yaml",
            "https://example.com/bp.yaml",
            "https://github.com.evil.example/bp.yaml",
            "https://192.168.1.10/bp.yaml",
            "file:///config/secrets.yaml",
        ],
    )
    async def test_import_only_from_known_https_sources(self, bp, url):
        assert "only be imported over https" in (await blueprints.import_blueprint(url))["error"]
        assert bp.sent("blueprint/import") == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("filename", "domain"),
        [
            ("../../configuration", "automation"),
            ("/etc/passwd", "automation"),
            ("a//b", "automation"),
            ("author/motion", "shell_command"),
        ],
    )
    async def test_import_refuses_unsafe_path_or_domain(self, bp, filename, domain):
        bp.results["blueprint/import"] = {
            "suggested_filename": filename,
            "raw_data": "x",
            "blueprint": {"metadata": {"domain": domain}},
            "exists": False,
        }
        bp.results["blueprint/save"] = None
        result = await blueprints.import_blueprint("https://github.com/a/b/blob/main/bp.yaml")
        assert "Refusing to save" in result["error"]
        assert bp.sent("blueprint/save") == []


class TestSystemHealth:
    @pytest.mark.asyncio
    async def test_health_is_read_from_the_first_event(self, ws):
        ws.results["system_health/info"] = {
            "type": "initial",
            "data": {"homeassistant": {"info": {"version": "2026.12.1"}}},
        }
        assert await system.get_system_health() == {"homeassistant": {"version": "2026.12.1"}}


class TestTraces:
    TRACE_LIST = [
        {
            "run_id": "old",
            "timestamp": {"start": "t1", "finish": "t2"},
            "state": "stopped",
            "script_execution": "failed_conditions",
            "trigger": "state of binary_sensor.door",
            "last_step": "condition/0",
        },
        {
            "run_id": "new",
            "timestamp": {"start": "t3", "finish": "t4"},
            "state": "stopped",
            "script_execution": "error",
            "error": "x" * 500,
        },
    ]

    @pytest.fixture
    def tr(self, ws):
        ws.results["trace/list"] = self.TRACE_LIST
        state = {"attributes": {"id": "1700000000000"}}
        with patch("app.api.traces.get_entity_state", AsyncMock(return_value=state)):
            yield ws

    @pytest.mark.asyncio
    async def test_list_uses_the_configuration_id_and_newest_first(self, tr):
        result = await traces.list_traces("automation.morning", limit=1)
        assert tr.sent("trace/list") == [{"domain": "automation", "item_id": "1700000000000"}]
        assert result["count"] == 1
        assert result["runs"][0]["run_id"] == "new"
        assert len(result["runs"][0]["error"]) == 301

    @pytest.mark.asyncio
    async def test_scripts_use_their_object_id(self, tr):
        await traces.list_traces("script.good_night", "script")
        assert tr.sent("trace/list") == [{"domain": "script", "item_id": "good_night"}]

    @pytest.mark.asyncio
    async def test_automation_without_id_falls_back_to_object_id(self, ws):
        ws.results["trace/list"] = []
        with patch(
            "app.api.traces.get_entity_state", AsyncMock(return_value={"error": "not found"})
        ):
            result = await traces.list_traces("morning")
        assert ws.sent("trace/list")[0]["item_id"] == "morning"
        assert "No trace stored" in result["note"]

    @pytest.mark.asyncio
    async def test_trace_steps_are_ordered_and_compact(self, tr):
        tr.results["trace/get"] = {
            **self.TRACE_LIST[0],
            "config": {"big": "omitted"},
            "trace": {
                "condition/0": [{"timestamp": "t2", "result": {"result": False}}],
                "trigger/0": [
                    {"timestamp": "t1", "changed_variables": {"trigger": {}, "this": {}}}
                ],
                "action/0": [{"timestamp": "t3", "error": "boom"}],
            },
        }
        result = await get_traces("automation.morning", run_id="old")
        assert tr.sent("trace/get") == [
            {"domain": "automation", "item_id": "1700000000000", "run_id": "old"}
        ]
        assert "config" not in result
        assert result["script_execution"] == "failed_conditions"
        assert result["steps"] == [
            {"path": "trigger/0", "timestamp": "t1", "changed_variables": ["this", "trigger"]},
            {"path": "condition/0", "timestamp": "t2", "result": {"result": False}},
            {"path": "action/0", "timestamp": "t3", "error": "boom"},
        ]

    @pytest.mark.asyncio
    async def test_tool_lists_without_run_id_and_rejects_other_domains(self, tr):
        assert (await get_traces("automation.morning"))["count"] == 2
        assert "Invalid domain" in (await get_traces("light.x", domain="light"))["error"]
        assert "Invalid domain" in (await get_traces("x", "light", run_id="r"))["error"]


class TestManageItem:
    """manage_item routes the new item types to the registries."""

    @pytest.mark.asyncio
    async def test_registry_items(self, ws):
        ws.results.update(
            {
                "config/area_registry/create": {"area_id": "garage"},
                "config/floor_registry/create": {"floor_id": "attic"},
                "config/label_registry/update": {"label_id": "eco"},
                "config/entity_registry/update": {"entity_entry": {"entity_id": "light.lamp"}},
                "config/device_registry/update": {"id": "dev1"},
                "config/floor_registry/delete": None,
                "config/entity_registry/remove": None,
            }
        )
        await unified.manage_item("create", "area", config={"name": "Garage", "icon": "mdi:car"})
        assert ws.sent("config/area_registry/create") == [{"name": "Garage", "icon": "mdi:car"}]
        await unified.manage_item("create", "floor", config={"name": "Attic", "level": 2})
        await unified.manage_item("update", "label", "eco", {"color": "green"})
        await unified.manage_item("update", "entity", "light.lamp", {"area_id": "office"})
        await unified.manage_item("delete", "floor", "attic")
        await unified.manage_item("delete", "entity", "light.lamp")
        assert ws.sent("config/entity_registry/remove") == [{"entity_id": "light.lamp"}]

    @pytest.mark.asyncio
    async def test_enable_and_disable_entities_and_devices(self, ws):
        ws.results.update(
            {
                "config/entity_registry/update": {"entity_entry": {}},
                "config/device_registry/update": {},
            }
        )
        await unified.manage_item("disable", "entity", "sensor.power")
        await unified.manage_item("enable", "entity", "sensor.power")
        await unified.manage_item("disable", "device", "dev1")
        sent = ws.sent("config/entity_registry/update")
        assert sent[0]["disabled_by"] == "user"
        assert sent[1]["disabled_by"] is NULL
        assert ws.sent("config/device_registry/update")[0]["disabled_by"] == "user"

    @pytest.mark.asyncio
    async def test_scripts_and_scenes(self, ws, mock_httpx_client):
        mock_httpx_client.post.return_value.json = lambda: {"result": "ok"}
        with (
            patch("app.api.scripts.get_client", AsyncMock(return_value=mock_httpx_client)),
            patch("app.api.scenes.get_client", AsyncMock(return_value=mock_httpx_client)),
        ):
            saved = await unified.manage_item(
                "create", "script", "script.good_night", {"alias": "Night", "sequence": []}
            )
            assert saved["status"] == "saved"
            assert mock_httpx_client.post.call_args.args[0].endswith(
                "/api/config/script/config/good_night"
            )
            assert (
                "sequence"
                in (await unified.manage_item("update", "script", "x", {"a": 1}))["error"]
            )
            assert (
                "item_id"
                in (await unified.manage_item("create", "script", config={"sequence": []}))["error"]
            )
            assert (await unified.manage_item("delete", "script", "good_night"))["status"] == (
                "deleted"
            )
            assert mock_httpx_client.delete.call_args.args[0].endswith(
                "/api/config/script/config/good_night"
            )

            await unified.manage_item("update", "scene", "123", {"name": "Movie", "entities": {}})
            assert mock_httpx_client.post.call_args.args[0].endswith("/api/config/scene/config/123")
            assert mock_httpx_client.post.call_args.kwargs["json"]["id"] == "123"
            assert (
                "entities" in (await unified.manage_item("update", "scene", "1", {"a": 1}))["error"]
            )
            assert (await unified.manage_item("delete", "scene", "123"))["scene_id"] == "123"

    @pytest.mark.asyncio
    async def test_unsupported_combinations(self, ws):
        assert (
            "not supported"
            in (await unified.manage_item("create", "entity", config={"a": 1}))["error"]
        )
        assert "item_id is required" in (await unified.manage_item("delete", "label"))["error"]
        assert "Invalid item_type" in (await unified.manage_item("create", "planet"))["error"]
