# Backups

Backups go through Home Assistant's own backup manager, so they work on every
installation type and see every location you configured (local disk, network storage,
Home Assistant Cloud).

## Listing

```
list_items(item_type="backup")
```

Each backup has its `backup_id`, name, date, size, the locations it is stored in,
whether it is password protected, and what it contains. `get_item(item_type="backup",
item_id=...)` returns the full details, add-on by add-on.

## Creating

```
manage_item(action="create", item_type="backup")
```

Without a configuration, the backup uses the automatic backup settings of Home
Assistant: what is included, where it is stored, and the encryption key. This is the
recommended way.

```
manage_item(action="create", item_type="backup", config={"name": "Before update", "password": "..."})
```

With a name, a complete backup is written to the local disk. The call returns a job ID:
the backup runs in the background.

## Deleting and restoring

```
manage_item(action="delete", item_type="backup", item_id="<backup_id>")
restore_backup_tool(backup_slug="<backup_id>", password="...")
```

!!! danger "Restoring replaces the running system"
    Home Assistant restarts and its configuration and history are replaced by the
    backup's. There is no undo.

None of the writing actions are available in [read-only mode](read-only.md).
