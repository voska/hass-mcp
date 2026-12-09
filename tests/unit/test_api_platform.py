"""Unit tests for dashboards, the Supervisor, backups, updates, repairs, to-do lists,
cameras, categories, groups, energy and HACS."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api import (
    backups,
    camera,
    categories,
    dashboards,
    energy,
    groups,
    hacs,
    repairs,
    supervisor,
    system,
    todo,
    updates,
)
from app.core import readonly
from app.core.cache.manager import get_cache_manager
from app.core.websocket import NULL, HassWebSocketError
from app.tools import platform, unified

CONFIG = {
    "title": "Home",
    "views": [
        {"title": "Main", "path": "main", "cards": [{"type": "entities"}, {"type": "gauge"}]},
        {
            "title": "Energy",
            "path": "energy",
            "type": "sections",
            "sections": [{"cards": [{"type": "tile"}]}, {"cards": [{"type": "tile"}]}],
        },
    ],
}
STATES = [
    {
        "entity_id": "update.core",
        "state": "on",
        "attributes": {
            "friendly_name": "Core",
            "installed_version": "1.0",
            "latest_version": "1.1",
        },
    },
    {
        "entity_id": "update.addon",
        "state": "off",
        "attributes": {"friendly_name": "Addon", "installed_version": "2", "latest_version": "2"},
    },
    {"entity_id": "todo.shopping", "state": "2", "attributes": {"friendly_name": "Shopping"}},
    {"entity_id": "camera.door", "state": "idle", "attributes": {"friendly_name": "Door"}},
    {
        "entity_id": "group.lights",
        "state": "on",
        "attributes": {"friendly_name": "Lights", "entity_id": ["light.a", "light.b"]},
    },
    {"entity_id": "light.a", "state": "on", "attributes": {}},
]
BACKUP = {
    "backup_id": "abc",
    "name": "Nightly",
    "date": "2026-12-09T03:00:00+01:00",
    "agents": {
        "hassio.local": {"size": 100, "protected": True},
        "hassio.nas": {"size": 100, "protected": True},
    },
    "with_automatic_settings": True,
    "homeassistant_included": True,
    "homeassistant_version": "2026.12.0",
    "database_included": True,
    "addons": [{"slug": "a"}],
    "folders": ["ssl"],
    "failed_agent_ids": [],
}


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
    fake_ws.results["get_states"] = STATES
    return fake_ws


def _http(status=200, text="", content=b"", content_type="text/plain"):
    response = MagicMock()
    response.status_code = status
    response.text = text
    response.content = content
    response.headers = {"content-type": content_type}
    client = MagicMock()
    client.get = AsyncMock(return_value=response)
    return client


class TestDashboards:
    @pytest.mark.asyncio
    async def test_list_puts_the_default_dashboard_first(self, ws):
        ws.results["lovelace/dashboards/list"] = [{"id": "energy_view", "url_path": "energy-view"}]
        result = await dashboards.list_dashboards()
        assert [d["url_path"] for d in result] == [None, "energy-view"]

    @pytest.mark.asyncio
    async def test_config_is_summarised_by_default(self, ws):
        ws.results["lovelace/config"] = CONFIG
        result = await dashboards.get_dashboard_config("energy-view")
        assert ws.sent("lovelace/config") == [{"url_path": "energy-view"}]
        assert result["view_count"] == 2
        assert result["views"][0] == {
            "index": 0,
            "title": "Main",
            "path": "main",
            "icon": None,
            "type": "masonry",
            "sections": 0,
            "cards": 2,
            "card_types": ["entities", "gauge"],
        }
        assert result["views"][1]["cards"] == 2
        assert result["views"][1]["sections"] == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize("view", ["1", 1, "energy", "Energy"])
    async def test_one_view_by_index_path_or_title(self, ws, view):
        ws.results["lovelace/config"] = CONFIG
        result = await dashboards.get_dashboard_config(None, view)
        assert result["index"] == 1
        assert result["view"]["path"] == "energy"

    @pytest.mark.asyncio
    async def test_unknown_view_full_and_strategy(self, ws):
        ws.results["lovelace/config"] = CONFIG
        assert "not found" in (await dashboards.get_dashboard_config(None, "nope"))["error"]
        assert (await dashboards.get_dashboard_config(None, full=True))["config"] == CONFIG
        ws.results["lovelace/config"] = {"strategy": {"type": "original-states"}}
        result = await dashboards.get_dashboard_config()
        assert result["strategy"] == {"type": "original-states"}

    @pytest.mark.asyncio
    async def test_unknown_dashboard_reports_the_error(self, ws):
        ws.results["lovelace/config"] = HassWebSocketError("Unknown config specified: x")
        assert "Unknown config" in (await dashboards.get_dashboard_config("x"))["error"]

    @pytest.mark.asyncio
    async def test_save_requires_a_configuration(self, ws):
        ws.results["lovelace/config/save"] = None
        assert "error" in await dashboards.save_dashboard_config(None, {"title": "x"})
        assert ws.sent("lovelace/config/save") == []
        result = await dashboards.save_dashboard_config("energy-view", CONFIG)
        assert result == {"status": "saved", "url_path": "energy-view"}
        assert ws.sent("lovelace/config/save") == [{"url_path": "energy-view", "config": CONFIG}]

    @pytest.mark.asyncio
    async def test_create_update_delete(self, ws):
        ws.results["lovelace/dashboards/create"] = {"id": "my_view"}
        ws.results["lovelace/dashboards/update"] = {"id": "my_view"}
        ws.results["lovelace/dashboards/delete"] = None
        assert "hyphen" in (await dashboards.create_dashboard("myview", "My"))["error"]
        await dashboards.create_dashboard("my-view", "My", icon="mdi:home")
        assert ws.sent("lovelace/dashboards/create")[0] == {
            "url_path": "my-view",
            "title": "My",
            "icon": "mdi:home",
            "show_in_sidebar": True,
            "require_admin": False,
            "mode": "storage",
        }
        assert "Unknown fields" in (await dashboards.update_dashboard("my_view", {"x": 1}))["error"]
        assert "error" in await dashboards.update_dashboard("my_view", {})
        await dashboards.update_dashboard("my_view", {"title": "New"})
        assert ws.sent("lovelace/dashboards/update") == [
            {"dashboard_id": "my_view", "title": "New"}
        ]
        assert (await dashboards.delete_dashboard("my_view"))["status"] == "deleted"

    @pytest.mark.asyncio
    async def test_resources(self, ws):
        ws.results["lovelace/resources"] = [{"id": "1", "url": "/a.js", "type": "module"}]
        ws.results["lovelace/resources/create"] = {"id": "2"}
        ws.results["lovelace/resources/update"] = {"id": "2"}
        ws.results["lovelace/resources/delete"] = None
        assert len(await dashboards.list_resources()) == 1
        assert "error" in await dashboards.create_resource("/b.js", "exe")
        await dashboards.create_resource("/b.js")
        assert ws.sent("lovelace/resources/create") == [{"url": "/b.js", "res_type": "module"}]
        assert "error" in await dashboards.update_resource("2")
        await dashboards.update_resource("2", url="/c.js")
        assert (await dashboards.delete_resource("2"))["status"] == "deleted"

    @pytest.mark.asyncio
    async def test_manage_dashboard_tool(self, ws):
        ws.results["lovelace/config/save"] = None
        ws.results["lovelace/dashboards/delete"] = None
        ws.results["lovelace/resources/create"] = {"id": "2"}
        assert (await platform.manage_dashboard("save_config", "a-b", CONFIG))["status"] == "saved"
        assert "required" in (await platform.manage_dashboard("create", "a-b"))["error"]
        assert "dashboard_id" in (await platform.manage_dashboard("delete"))["error"]
        assert (await platform.manage_dashboard("delete", dashboard_id="x"))["status"] == "deleted"
        assert "config.url" in (await platform.manage_dashboard("add_resource"))["error"]
        await platform.manage_dashboard("add_resource", config={"url": "/x.js"})
        assert "resource_id" in (await platform.manage_dashboard("delete_resource"))["error"]
        assert "Invalid action" in (await platform.manage_dashboard("explode"))["error"]


class TestSupervisor:
    @pytest.mark.asyncio
    async def test_list_addons(self, ws):
        ws.results["supervisor/api"] = {
            "addons": [
                {"slug": "core_ssh", "name": "SSH", "description": "Terminal", "state": "started"},
                {"slug": "core_mosquitto", "name": "Mosquitto", "description": "MQTT broker"},
            ]
        }
        result = await supervisor.list_addons()
        assert [a["slug"] for a in result] == ["core_mosquitto", "core_ssh"]
        assert ws.sent("supervisor/api") == [{"endpoint": "/addons", "method": "get", "data": None}]
        assert [a["slug"] for a in await supervisor.list_addons("mqtt")] == ["core_mosquitto"]

    @pytest.mark.asyncio
    async def test_addon_info_hides_credentials(self, ws):
        ws.results["supervisor/api"] = {
            "slug": "core_mosquitto",
            "long_description": "x" * 5000,
            "options": {
                "logins": [{"username": "mqtt", "password": "hunter2"}],
                "api_key": "abc",
                "require_certificate": False,
                "port": 1883,
            },
        }
        result = await supervisor.get_addon_info("core_mosquitto")
        assert "long_description" not in result
        assert result["options"] == {
            "logins": [{"username": "mqtt", "password": "<redacted>"}],
            "api_key": "<redacted>",
            "require_certificate": False,
            "port": 1883,
        }

    def test_redaction_covers_subtrees_and_name_value_pairs(self):
        options = {
            "credentials": {"user": "admin", "pw": "hunter2", "nested": [{"x": "y"}]},
            "env_vars": [
                {"name": "API_TOKEN", "value": "abc"},
                {"name": "TZ", "value": "Europe/Paris"},
            ],
            "args": ["--verbose", "SECRET_KEY=abc", "MODE=fast"],
            "tokens": ["a", "b"],
            "ssl": True,
            "host": "broker.local",
        }
        assert supervisor._redact(options) == {
            "credentials": {
                "user": "<redacted>",
                "pw": "<redacted>",
                "nested": [{"x": "<redacted>"}],
            },
            "env_vars": [
                {"name": "API_TOKEN", "value": "<redacted>"},
                {"name": "TZ", "value": "Europe/Paris"},
            ],
            "args": ["--verbose", "SECRET_KEY=<redacted>", "MODE=fast"],
            "tokens": ["<redacted>", "<redacted>"],
            "ssl": True,
            "host": "broker.local",
        }

    def test_nothing_survives_under_a_credential_key(self):
        """A password that itself looks like NAME=value must not keep its first half."""
        assert supervisor._redact({"password": "mykey=hunter2", "port": 1}) == {
            "password": "<redacted>",
            "port": 1,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("slug", ["", "../core/stop", "a/b", "A B", "x?y"])
    async def test_slug_is_validated(self, ws, slug):
        assert "Invalid add-on slug" in (await supervisor.get_addon_info(slug))["error"]
        assert "Invalid add-on slug" in (await supervisor.addon_action(slug, "restart"))["error"]
        assert "Invalid add-on slug" in (await supervisor.get_addon_logs(slug))["error"]
        assert ws.calls == []

    @pytest.mark.asyncio
    async def test_without_supervisor(self, ws):
        ws.results["supervisor/api"] = HassWebSocketError("Unknown command.", "unknown_command")
        result = await supervisor.get_supervisor_info("host")
        assert "Supervisor is not available" in result["error"]

    @pytest.mark.asyncio
    async def test_info_types(self, ws):
        ws.results["supervisor/api"] = {"disk_free": 10.0}
        assert await supervisor.get_supervisor_info("host") == {"disk_free": 10.0}
        assert ws.sent("supervisor/api")[0]["endpoint"] == "/host/info"
        assert "Invalid info_type" in (await supervisor.get_supervisor_info("x"))["error"]
        assert await unified.get_system_info("host") == {"disk_free": 10.0}

    @pytest.mark.asyncio
    async def test_addon_actions(self, ws):
        ws.results["supervisor/api"] = None
        assert (await supervisor.addon_action("core_ssh", "restart"))["status"] == "ok"
        await supervisor.addon_action("core_ssh", "update")
        assert [(c["endpoint"], c["method"]) for c in ws.sent("supervisor/api")] == [
            ("/addons/core_ssh/restart", "post"),
            ("/store/addons/core_ssh/update", "post"),
        ]
        assert "Invalid action" in (await supervisor.addon_action("core_ssh", "uninstall"))["error"]

    @pytest.mark.asyncio
    async def test_addon_logs(self):
        text = "\n".join(f"\x1b[32mline {i}\x1b[0m" for i in range(10))
        client = _http(text=text)
        with patch("app.api.supervisor.get_client", AsyncMock(return_value=client)):
            result = await supervisor.get_addon_logs("core_ssh", 3)
        assert result["log"] == "line 7\nline 8\nline 9"
        assert result["total_lines"] == 10
        assert client.get.call_args.args[0].endswith("/api/hassio/addons/core_ssh/logs")
        with patch("app.api.supervisor.get_client", AsyncMock(return_value=_http(403))):
            assert "not available" in (await supervisor.get_addon_logs("core_ssh"))["error"]

    @pytest.mark.asyncio
    async def test_manage_addon_tool(self, ws):
        ws.results["supervisor/api"] = {"slug": "core_ssh"}
        assert (await platform.manage_addon("info", "core_ssh"))["slug"] == "core_ssh"
        assert (await platform.manage_addon("stop", "core_ssh"))["action"] == "stop"
        assert "Invalid action" in (await platform.manage_addon("uninstall", "core_ssh"))["error"]


class TestBackups:
    @pytest.mark.asyncio
    async def test_list(self, ws):
        older = {**BACKUP, "backup_id": "old", "date": "2026-12-01T03:00:00+01:00"}
        ws.results["backup/info"] = {"backups": [older, BACKUP], "state": "idle"}
        result = await backups.list_backups()
        assert result["available"] is True
        assert [b["backup_id"] for b in result["backups"]] == ["abc", "old"]
        first = result["backups"][0]
        assert first["slug"] == "abc"
        assert first["size"] == 100
        assert first["locations"] == ["hassio.local", "hassio.nas"]
        assert first["protected"] is True
        assert first["addons"] == 1
        assert len(await unified.list_items("backup")) == 2

    @pytest.mark.asyncio
    async def test_details(self, ws):
        ws.results["backup/details"] = {"backup": BACKUP}
        assert await backups.get_backup("abc") == BACKUP
        assert await unified.get_item("backup", "abc") == BACKUP
        ws.results["backup/details"] = {"backup": None}
        assert "not found" in (await backups.get_backup("zzz"))["error"]

    @pytest.mark.asyncio
    async def test_create_with_automatic_settings(self, ws):
        ws.results["backup/generate_with_automatic_settings"] = {"backup_job_id": "j1"}
        result = await unified.manage_item("create", "backup")
        assert result == {"status": "started", "settings": "automatic", "backup_job_id": "j1"}

    @pytest.mark.asyncio
    async def test_create_named(self, ws):
        ws.results["backup/agents/info"] = {
            "agents": [{"agent_id": "hassio.nas"}, {"agent_id": "hassio.local"}]
        }
        ws.results["backup/generate"] = {"backup_job_id": "j2"}
        result = await backups.create_backup("Before update", "pw")
        sent = ws.sent("backup/generate")[0]
        assert sent["agent_ids"] == ["hassio.local"]
        assert sent["name"] == "Before update"
        assert sent["password"] == "pw"
        assert result["backup_job_id"] == "j2"
        ws.results["backup/agents/info"] = {"agents": []}
        assert "No backup location" in (await backups.create_backup("x"))["error"]

    @pytest.mark.asyncio
    async def test_restore(self, ws):
        ws.results["backup/details"] = {"backup": BACKUP}
        ws.results["backup/restore"] = None
        result = await backups.restore_backup("abc", "pw")
        assert result == {"status": "restoring", "backup_id": "abc", "location": "hassio.local"}
        assert ws.sent("backup/restore")[0] == {
            "backup_id": "abc",
            "agent_id": "hassio.local",
            "password": "pw",
            "restore_homeassistant": True,
            "restore_database": True,
        }
        ws.results["backup/details"] = {"backup": None}
        assert "not found" in (await backups.restore_backup("zzz"))["error"]
        assert len(ws.sent("backup/restore")) == 1

    @pytest.mark.asyncio
    async def test_delete(self, ws):
        ws.results["backup/delete"] = {"agent_errors": {}}
        assert (await backups.delete_backup("abc"))["status"] == "deleted"
        ws.results["backup/delete"] = {"agent_errors": {"hassio.nas": "offline"}}
        assert "not deleted everywhere" in (await backups.delete_backup("abc"))["error"]


class TestUpdates:
    @pytest.mark.asyncio
    async def test_list(self, ws):
        result = await updates.list_updates()
        assert result["available"] == 1
        assert [u["entity_id"] for u in result["updates"]] == ["update.core"]
        everything = await updates.list_updates(include_up_to_date=True)
        assert [u["entity_id"] for u in everything["updates"]] == ["update.core", "update.addon"]
        assert len(await unified.list_items("update")) == 1
        assert (await unified.get_system_info("updates"))["available"] == 1

    @pytest.mark.asyncio
    async def test_install_skip_clear(self, ws):
        with patch("app.api.updates.call_service", AsyncMock(return_value=[])) as call:
            assert "update entity" in (await updates.install_update("light.a"))["error"]
            await platform.manage_updates("install", "update.core", version="1.1", backup=True)
            await platform.manage_updates("skip", "update.core")
            await platform.manage_updates("clear_skipped", "update.core")
        assert [c.args for c in call.call_args_list] == [
            ("update", "install", {"entity_id": "update.core", "version": "1.1", "backup": True}),
            ("update", "skip", {"entity_id": "update.core"}),
            ("update", "clear_skipped", {"entity_id": "update.core"}),
        ]

    @pytest.mark.asyncio
    async def test_tool_validation_and_errors(self, ws):
        assert "Invalid action" in (await platform.manage_updates("explode"))["error"]
        assert "entity_id is required" in (await platform.manage_updates("install"))["error"]
        failure = AsyncMock(return_value={"error": "boom"})
        with patch("app.api.updates.call_service", failure):
            assert await updates.install_update("update.core") == {"error": "boom"}


class TestRepairsAndLogs:
    LOG = [
        {
            "name": "homeassistant.components.mqtt.client",
            "message": ["Broker down"],
            "level": "ERROR",
            "source": ["components/mqtt/client.py", 12],
            "timestamp": 1765250000.0,
            "first_occurred": 1765240000.0,
            "count": 3,
            "exception": "",
        },
        {
            "name": "custom_components.foo",
            "message": ["Slow update"],
            "level": "WARNING",
            "source": ["foo.py", 1],
            "timestamp": 1765260000.0,
            "first_occurred": 1765260000.0,
            "count": 1,
            "exception": "Traceback...",
        },
    ]

    @pytest.mark.asyncio
    async def test_repairs(self, ws):
        ws.results["repairs/list_issues"] = {
            "issues": [{"issue_id": "a", "ignored": False}, {"issue_id": "b", "ignored": True}]
        }
        assert (await repairs.list_repairs())["count"] == 1
        assert (await repairs.list_repairs(include_ignored=True))["count"] == 2
        assert [i["issue_id"] for i in await unified.list_items("repair")] == ["a"]

    @pytest.mark.asyncio
    async def test_system_log(self, ws):
        ws.results["system_log/list"] = self.LOG
        result = await repairs.get_system_log()
        assert result["total"] == 2
        assert result["by_level"] == {"ERROR": 1, "WARNING": 1}
        assert result["entries"][0]["logger"] == "custom_components.foo"
        assert result["entries"][1]["source"] == "components/mqtt/client.py:12"
        assert (await repairs.get_system_log(level="error"))["total"] == 1
        assert (await repairs.get_system_log(integration="mqtt"))["total"] == 1
        assert (await repairs.get_system_log(search_term="slow"))["total"] == 1
        assert len((await repairs.get_system_log(limit=1))["entries"]) == 1
        assert (await unified.get_system_data("system_log", level="ERROR"))["total"] == 1

    @pytest.mark.asyncio
    async def test_error_log_falls_back_to_the_system_log(self, ws):
        """Recent Home Assistant versions answer 404 on /api/error_log."""
        ws.results["system_log/list"] = self.LOG
        with patch("app.api.system.get_client", AsyncMock(return_value=_http(404))):
            result = await system.get_hass_error_log()
        assert result["source"] == "system_log"
        assert result["error_count"] == 1
        assert result["warning_count"] == 1
        assert result["integration_mentions"] == {"mqtt": 1}
        assert "Broker down (x3)" in result["log_text"]


class TestTodo:
    @pytest.mark.asyncio
    async def test_lists(self, ws):
        assert await todo.list_todo_lists() == [
            {"entity_id": "todo.shopping", "name": "Shopping", "open_items": "2"}
        ]
        assert await platform.manage_todo("lists") == await todo.list_todo_lists()

    @pytest.mark.asyncio
    async def test_items(self):
        answer = {"service_response": {"todo.shopping": {"items": [{"summary": "Milk"}]}}}
        with patch("app.api.todo.call_service", AsyncMock(return_value=answer)) as call:
            result = await platform.manage_todo("items", "todo.shopping", status="needs_action")
        assert result == {"entity_id": "todo.shopping", "count": 1, "items": [{"summary": "Milk"}]}
        call.assert_awaited_once_with(
            "todo",
            "get_items",
            {"entity_id": "todo.shopping", "status": ["needs_action"]},
            return_response=True,
        )

    @pytest.mark.asyncio
    async def test_add_update_remove(self):
        with patch("app.api.todo.call_service", AsyncMock(return_value=[])) as call:
            await platform.manage_todo("add", "todo.shopping", "Milk", due_date="2026-12-10")
            await platform.manage_todo("update", "todo.shopping", "Milk", status="completed")
            await platform.manage_todo("remove", "todo.shopping", "Milk")
        assert [c.args for c in call.call_args_list] == [
            (
                "todo",
                "add_item",
                {"entity_id": "todo.shopping", "item": "Milk", "due_date": "2026-12-10"},
            ),
            (
                "todo",
                "update_item",
                {"entity_id": "todo.shopping", "item": "Milk", "status": "completed"},
            ),
            ("todo", "remove_item", {"entity_id": "todo.shopping", "item": "Milk"}),
        ]

    @pytest.mark.asyncio
    async def test_validation(self):
        assert "Invalid action" in (await platform.manage_todo("explode"))["error"]
        assert "entity_id is required" in (await platform.manage_todo("items"))["error"]
        assert "item is required" in (await platform.manage_todo("add", "todo.x"))["error"]
        assert "to-do list" in (await todo.get_todo_items("light.x"))["error"]
        assert "status" in (await todo.get_todo_items("todo.x", "done"))["error"]
        assert "Nothing to update" in (await todo.update_todo_item("todo.x", "Milk"))["error"]


class TestCamera:
    @pytest.mark.asyncio
    async def test_list(self, ws):
        assert [c["entity_id"] for c in await unified.list_items("camera")] == ["camera.door"]

    @pytest.mark.asyncio
    async def test_snapshot(self):
        client = _http(content=b"\xff\xd8jpeg", content_type="image/jpeg; charset=binary")
        with patch("app.api.camera.get_client", AsyncMock(return_value=client)):
            image = await platform.get_camera_snapshot("camera.door")
        assert image.data == b"\xff\xd8jpeg"
        assert image._mime_type == "image/jpeg"
        assert client.get.call_args.args[0].endswith("/api/camera_proxy/camera.door")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("entity_id", ["light.x", "camera.x/../../config", "camera.x?token=1"])
    async def test_snapshot_only_of_a_camera(self, entity_id):
        with pytest.raises(camera.CameraError, match="camera entity"):
            await camera.get_snapshot(entity_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("client", "message"),
        [
            (_http(404), "not found"),
            (_http(500), "no image"),
            (_http(content=b"<html>", content_type="text/html"), "did not return an image"),
            (
                _http(content=b"x" * (camera.MAX_IMAGE_BYTES + 1), content_type="image/jpeg"),
                "too large",
            ),
        ],
    )
    async def test_snapshot_failures(self, client, message):
        with (
            patch("app.api.camera.get_client", AsyncMock(return_value=client)),
            pytest.raises(camera.CameraError, match=message),
        ):
            await camera.get_snapshot("camera.door")


class TestCategoriesGroupsEnergy:
    @pytest.mark.asyncio
    async def test_categories(self, ws):
        ws.results["config/category_registry/list"] = [{"category_id": "c1", "name": "Lights"}]
        ws.results["config/category_registry/create"] = {"category_id": "c2"}
        ws.results["config/category_registry/update"] = {"category_id": "c2"}
        ws.results["config/category_registry/delete"] = None
        assert await unified.list_items("category", domain="script") == [
            {"category_id": "c1", "name": "Lights", "scope": "script"}
        ]
        assert ws.sent("config/category_registry/list") == [{"scope": "script"}]
        assert "scope must be" in (await categories.list_categories("light"))[0]["error"]
        await unified.manage_item("create", "category", config={"scope": "scene", "name": "N"})
        assert ws.sent("config/category_registry/create") == [
            {"scope": "scene", "name": "N", "icon": None}
        ]
        await unified.manage_item("update", "category", "c2", {"name": "M", "icon": ""})
        assert ws.sent("config/category_registry/update")[0] == {
            "scope": "automation",
            "category_id": "c2",
            "name": "M",
            "icon": NULL,
        }
        assert "error" in await categories.update_category("automation", "c2")
        result = await unified.manage_item("delete", "category", "c2", {"scope": "scene"})
        assert result == {"status": "deleted", "scope": "scene", "category_id": "c2"}

    @pytest.mark.asyncio
    async def test_groups(self, ws):
        listed = await unified.list_items("group")
        assert listed[0]["entities"] == ["light.a", "light.b"]
        with patch("app.api.groups.call_service", AsyncMock(return_value=[])) as call:
            await unified.manage_item("create", "group", "kitchen", {"entities": ["light.a"]})
            await unified.manage_item(
                "update", "group", "group.kitchen", {"add_entities": ["light.b"]}
            )
            await unified.manage_item("delete", "group", "kitchen")
        assert [c.args for c in call.call_args_list] == [
            ("group", "set", {"object_id": "kitchen", "entities": ["light.a"]}),
            ("group", "set", {"object_id": "kitchen", "add_entities": ["light.b"]}),
            ("group", "remove", {"object_id": "kitchen"}),
        ]
        assert "object ID" in (await groups.set_group("Bad Name", name="x"))["error"]
        assert "Nothing to set" in (await groups.set_group("kitchen"))["error"]

    @pytest.mark.asyncio
    async def test_energy(self, ws):
        ws.results["energy/get_prefs"] = {"energy_sources": []}
        ws.results["energy/validate"] = {"energy_sources": []}
        assert await unified.get_system_info("energy") == {"energy_sources": []}
        assert await energy.validate_energy_preferences() == {"energy_sources": []}


class TestHacs:
    REPOS = [
        {"id": "1", "full_name": "a/card", "name": "Card", "category": "plugin", "installed": True},
        {
            "id": "2",
            "full_name": "b/integration",
            "name": "Thing",
            "category": "integration",
            "installed": True,
            "pending_upgrade": True,
        },
        {"id": "3", "full_name": "c/other", "name": "Other", "installed": False},
    ]

    @pytest.mark.asyncio
    async def test_not_installed(self, ws):
        ws.results["hacs/info"] = HassWebSocketError("Unknown command.", "unknown_command")
        assert "not installed" in (await platform.manage_hacs("info"))["error"]

    @pytest.mark.asyncio
    async def test_list(self, ws):
        ws.results["hacs/repositories/list"] = self.REPOS
        result = await platform.manage_hacs("list")
        assert [r["id"] for r in result["repositories"]] == ["2", "1"]
        assert result["pending_upgrades"] == 1
        everything = await hacs.list_repositories(installed_only=False, search_query="other")
        assert [r["id"] for r in everything["repositories"]] == ["3"]
        assert "category must be" in (await hacs.list_repositories("nope"))["error"]
        await hacs.list_repositories("plugin")
        assert ws.sent("hacs/repositories/list")[-1] == {"categories": ["plugin"]}

    @pytest.mark.asyncio
    async def test_repository_and_download(self, ws):
        ws.results["hacs/repository/info"] = {"id": "1"}
        ws.results["hacs/repository/download"] = None
        assert await platform.manage_hacs("repository", "1") == {"id": "1"}
        result = await platform.manage_hacs("download", "1", version="2.0")
        assert result["status"] == "downloaded"
        assert ws.sent("hacs/repository/download") == [{"repository": "1", "version": "2.0"}]
        assert "repository_id" in (await platform.manage_hacs("download"))["error"]
        assert "Invalid action" in (await platform.manage_hacs("explode"))["error"]


class TestReadOnlyGuard:
    """What phase 3 reads is allowed, what it writes is refused at the transport."""

    @pytest.mark.parametrize(
        "message",
        [
            {"type": "system_log/list"},
            {"type": "backup/info"},
            {"type": "backup/details", "backup_id": "x"},
            {"type": "backup/agents/info"},
            {"type": "lovelace/dashboards/list"},
            {"type": "lovelace/resources"},
            {"type": "repairs/list_issues"},
            {"type": "energy/get_prefs"},
            {"type": "hacs/repositories/list"},
            {"type": "supervisor/api", "endpoint": "/addons/core_ssh/info", "method": "get"},
        ],
    )
    def test_reads(self, message):
        assert readonly.is_safe_ws_command(message)

    @pytest.mark.parametrize(
        "message",
        [
            {"type": "lovelace/config/save"},
            {"type": "lovelace/dashboards/create"},
            {"type": "lovelace/dashboards/update"},
            {"type": "lovelace/dashboards/delete"},
            {"type": "lovelace/resources/create"},
            {"type": "lovelace/resources/update"},
            {"type": "lovelace/resources/delete"},
            {"type": "backup/generate"},
            {"type": "backup/generate_with_automatic_settings"},
            {"type": "backup/restore"},
            {"type": "backup/delete"},
            {"type": "config/category_registry/create"},
            {"type": "config/category_registry/update"},
            {"type": "config/category_registry/delete"},
            {"type": "hacs/repository/download"},
            {"type": "supervisor/api", "endpoint": "/addons/core_ssh/stop", "method": "post"},
            {"type": "supervisor/api", "endpoint": "/store/addons/x/update", "method": "POST"},
        ],
    )
    def test_writes(self, message):
        assert not readonly.is_safe_ws_command(message)

    @pytest.mark.parametrize(
        "path",
        [
            "/api/services/update/install",
            "/api/services/update/skip",
            "/api/services/todo/add_item",
            "/api/services/todo/remove_item",
            "/api/services/group/set",
            "/api/services/group/remove",
        ],
    )
    def test_service_writes(self, path):
        assert not readonly.is_safe_http_request("POST", f"http://ha:8123{path}")

    def test_service_and_http_reads(self):
        assert readonly.is_safe_http_request("POST", "http://ha:8123/api/services/todo/get_items")
        assert readonly.is_safe_http_request("GET", "http://ha:8123/api/camera_proxy/camera.door")
        assert readonly.is_safe_http_request("GET", "http://ha:8123/api/hassio/addons/x/logs")
