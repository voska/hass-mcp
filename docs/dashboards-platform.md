# Dashboards, Add-ons, Updates and More

Everything here uses Home Assistant's WebSocket API. Reads are available in
[read-only mode](read-only.md); every write is refused there.

## Dashboards

```
list_items(item_type="dashboard")            # the dashboards
get_dashboard()                               # summary of the default one
get_dashboard(url_path="energy-view", view="0")   # one view, with all its cards
get_dashboard(url_path="energy-view", full=True)  # the whole configuration
```

A dashboard configuration can be several hundred kilobytes. `get_dashboard` therefore
answers with a summary first: for each view its title, path, number of cards and card
types. Ask for one view to get its cards.

`manage_dashboard` writes:

| Action | What it does |
|---|---|
| `save_config` | Replaces the whole configuration of a dashboard |
| `create`, `update`, `delete` | Manages the dashboards themselves |
| `add_resource`, `update_resource`, `delete_resource` | Manages custom cards and modules |

!!! warning "`save_config` replaces everything"
    Read the configuration with `full=True`, change it, and save the whole of it. A view
    left out is deleted. Dashboards in YAML mode cannot be changed.

## Add-ons and the Supervisor

Home Assistant OS and Supervised installations only.

```
list_items(item_type="addon")
manage_addon(action="info", slug="core_mosquitto")
manage_addon(action="logs", slug="core_mosquitto", lines=50)
manage_addon(action="restart", slug="core_mosquitto")
get_system_info(info_type="host")        # disk space, kernel, hardware
get_system_info(info_type="resolution")  # what the Supervisor reports as unhealthy
```

`info_type` also accepts `supervisor`, `os`, `core` and `network`. Add-on options whose
name looks like a credential (password, token, key...) are replaced by `<redacted>`.

## Updates

```
manage_updates()                                  # what can be updated
manage_updates(action="install", entity_id="update.home_assistant_core_update", backup=True)
manage_updates(action="skip", entity_id="update.some_firmware")
```

Covers Home Assistant itself, the operating system, add-ons, device firmware and HACS.

## Repairs and logs

```
get_system_info(info_type="repairs")
get_system_data(data_type="system_log", level="ERROR")
get_system_data(data_type="error_log", integration="mqtt")
```

`system_log` returns the errors and warnings logged since start, grouped, with how often
each occurred and its traceback. `error_log` returns text; on Home Assistant versions
that no longer serve the log file it is rebuilt from the system log.

## To-do lists

```
manage_todo(action="lists")
manage_todo(action="items", entity_id="todo.shopping_list", status="needs_action")
manage_todo(action="add", entity_id="todo.shopping_list", item="Milk")
manage_todo(action="update", entity_id="todo.shopping_list", item="Milk", status="completed")
```

## Cameras

```
list_items(item_type="camera")
get_camera_snapshot(entity_id="camera.front_door")
```

Returns the current image, so the assistant can look at it.

## Energy, categories, groups

```
get_system_info(info_type="energy")                  # sources and tracked devices
list_items(item_type="category", domain="automation")
manage_item(action="create", item_type="category", config={"scope": "automation", "name": "Lights"})
list_items(item_type="group")
manage_item(action="create", item_type="group", item_id="kitchen_lights", config={"entities": ["light.a", "light.b"]})
```

The statistic IDs in the energy configuration can be passed to
[`get_history`](history-metrics.md) with `source="statistics"`.

## HACS

Only when HACS is installed.

```
manage_hacs(action="list")                       # installed, pending upgrades first
manage_hacs(action="list", installed_only=False, search_query="mushroom")
manage_hacs(action="download", repository_id="123456")
manage_hacs(action="add_repository", repository_id="owner/name", category="plugin")
```

## Helpers, integrations, voice pipelines

```
manage_item(action="create", item_type="helper", config={"type": "input_number", "name": "Target", "min": 15, "max": 25})
manage_item(action="update", item_type="helper", item_id="input_number.target", config={"max": 28})
manage_item(action="delete", item_type="helper", item_id="input_number.target")
manage_item(action="disable", item_type="integration", item_id="<entry_id>")
manage_item(action="reload", item_type="integration", item_id="<entry_id>")
list_items(item_type="assist_pipeline")
manage_item(action="update", item_type="assist_pipeline", item_id="<id>", config={"tts_voice": "..."})
```

`update` on a helper changes its settings; `update_helper` changes its value. Helpers
defined in YAML cannot be changed. Deleting an integration removes its devices and
entities.

Calendar events are changed with `update_calendar_event_tool` and
`delete_calendar_event_tool`, using the `uid` returned by `get_calendar_events`.

## Radio networks and log levels

```
get_radio_info()                                  # Zigbee (ZHA), Z-Wave, Thread
get_radio_info(radio="zha", include_devices=True) # link quality, last seen
get_system_info(info_type="log_levels")
set_log_level(logger_name="mqtt", level="debug")  # until the next restart
get_system_info(info_type="themes")
```

`get_radio_info` only reads: pairing and removing devices is left to Home Assistant's
own interface.

The energy configuration is changed with `manage_item(action="update",
item_type="energy", config={"device_consumption": [...]})`; each key given replaces its
whole list.
