# Read-Only Mode

Read-only mode lets you connect an AI assistant to a production Home Assistant without
giving it the ability to change anything.

```bash
export HASS_MCP_READ_ONLY=true
```

The mode is set when the server starts. No tool can turn it off.

## What it does

Two independent layers apply:

1. **Tools.** Tools that only write are not exposed to the client, so the model never sees
   them. Tools that mix reads and writes stay available but refuse their write actions.
2. **Transport.** Every HTTP request and WebSocket command is checked against an allowlist
   of known reads before it leaves the server. Anything else is refused, whichever tool
   sent it. This is the guarantee: a tool classified wrongly still cannot write.

### Hidden tools

`entity_action`, `manage_item`, `call_service_tool`, `call_service_simple_tool`,
`run_script_tool`, `reload_integration_tool`, `restart_ha`, `import_blueprint_tool`,
`create_automation_from_blueprint_tool`, `create_calendar_event_tool`,
`update_helper_tool`, `restore_backup_tool`, `manage_dashboard`,
`update_calendar_event_tool`, `delete_calendar_event_tool`, `set_log_level`.

### Restricted actions

| Tool | Refused in read-only mode |
|------|---------------------------|
| `manage_events` | `action="fire"` |
| `manage_notifications` | `action="send"`, `action="test"` |
| `manage_webhooks` | `action="test"` |
| `manage_addon` | `action="start"`, `"stop"`, `"restart"`, `"update"` |
| `manage_updates` | `action="install"`, `"skip"`, `"clear_skipped"` |
| `manage_todo` | `action="add"`, `"update"`, `"remove"` |
| `manage_hacs` | `action="download"`, `"add_repository"`, `"remove_repository"` |

### What still works

Everything that reads: entity states and search, lists and configurations of automations,
scripts, scenes, devices and areas, history and statistics, the logbook, diagnostics,
template rendering, and the read-only services `calendar.get_events`, `todo.get_items`
and `weather.get_forecasts`.

## Checking the mode

The `get_server_mode` tool reports whether the server is read-only and lists the exposed,
hidden and restricted tools.

## Going further

Read-only mode protects against the server sending writes. For defence in depth, also give
the server a long-lived token from a Home Assistant user that is not an administrator.
