# Protecting secrets

Everything a tool returns goes to a language model, and a model can be manipulated by
text it reads (an entity name, a calendar event, a log line). Hass-MCP therefore limits
what can be requested and removes credentials from what is returned. These controls are
on by default and apply in every mode; [read-only mode](read-only.md) is a separate
control that sits on top of them.

## What is protected

| Control | What it does |
|---|---|
| Identifier check | An entity, automation, script, scene or integration ID that contains `..`, `?`, `#`, `%`, a backslash or a space is refused before any request is built. A crafted ID can no longer turn a read into a request to another endpoint. |
| Endpoint allowlist | The server only calls the Home Assistant REST endpoints it is written to use, on the configured `HA_URL` host. Diagnostics downloads, Supervisor proxies, authentication endpoints and anything else are refused, whatever the tool. |
| Output redaction | In every tool and resource result: values stored under credential names (`password`, `access_token`, `api_key`, `client_secret`, `webhook_id`, `pin`, network keys, ...) and credentials recognisable in text (bearer tokens, JWTs, `user:password@` in URLs, `?token=` style parameters, webhook URLs, private keys, alarm codes in service data) are replaced with `<redacted>`. The server's own token and passwords are always removed. |
| Templates | Templates that name a credential are refused, and long random values are removed from the result. |
| Read-only allowlist | Only named read commands are accepted over the WebSocket. Commands that return credentials (application credentials, backup settings) are not on the list. Supervisor reads are limited to add-on and system information. |
| Logs | The same redaction is applied to the server's log lines. Service data, event payloads and webhook IDs are no longer logged. |
| File cache | The cache directory is created private to the user (mode 700). |

## Settings

| Variable | Default | Effect |
|---|---|---|
| `HASS_MCP_REDACT` | `true` | Set to `false` to return data as Home Assistant sends it. |
| `HASS_MCP_REDACT_ALLOW` | empty | Comma-separated key names to leave readable, for example `webhook_id` if you want the model to see webhook IDs so it can test them. |
| `HASS_MCP_REDACT_LOCATION` | `false` | Set to `true` to also hide GPS coordinates (`latitude`, `longitude`, `gps`). |
| `HASS_MCP_TEMPLATES` | `restricted` | `off` refuses every template. `unrestricted` removes the template checks. |

## Limits

Redaction recognises names and shapes. A secret stored under an ordinary name and with
no recognisable form (a password typed into a `description` field, for example) is
returned as it is.

The template restriction stops the obvious routes. A template is a program: one written
to transform a value before returning it can defeat the filter. If the model must never
be able to read camera tokens or similar values, set `HASS_MCP_TEMPLATES=off`.

Location data, names and the state of the home are not treated as secrets. Camera
snapshots are returned to the model when it asks for them.

When a remote embedding provider is configured for semantic search (OpenAI or Cohere),
entity names, areas and device names are sent to that provider. The default provider
runs locally.
