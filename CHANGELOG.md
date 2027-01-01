# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.12.3] - 2027-01-01

### Fixed
- `homeassistant.toggle` with a cover under `target.entity_id` now returns
  an error. Home Assistant ignores `target` in that call, so nothing moved
  but it was reported as successful.
  Thanks to @zhaozhan110527-commits ([#123]).
- `call_service_tool` now rejects `target` in `data` for `homeassistant.toggle`,
  `homeassistant.turn_on` and `homeassistant.turn_off`. These calls could
  report success without changing any entities. Put `entity_id` at the top
  level of `data` ([#124]).

## [0.12.2] - 2026-12-31

### Fixed
- Automation and script config redaction now also covers `passphrase`,
  `encryption_key`, `signing_key` and similar key material, OAuth URL
  parameters such as `client_secret` and `refresh_token` (including in a
  URL fragment), and an `X-Api-Key:` header written into free text.
  Thanks to @zhaozhan110527-commits ([#121]).

## [0.12.1] - 2026-12-31

### Fixed
- `get_error_log(integration=...)` now also returns lines logged by an
  integration's submodules, such as `homeassistant.components.mqtt.client`,
  and by custom integrations (`custom_components.hacs`).
  `integration_mentions` counts these lines under the integration name.
  Thanks to @kresnapandu ([#118]).
- `list_entities` and `search_entities_tool` now reject a non-positive
  `limit` instead of returning every entity, matching the other tools.
  Thanks to @zhaozhan110527-commits ([#119]).

## [0.12.0] - 2026-12-29

### Changed
- `call_service_tool` now also refuses to toggle a cover (`cover.toggle`,
  or `homeassistant.toggle` when `entity_id` names a cover). Use
  `cover.open_cover` or `cover.close_cover` so the call says which way
  the door moves. Covers reached through a group, area, device, floor or
  label are not checked.
  Thanks to @zhaozhan110527-commits ([#113], [#116]).

## [0.11.0] - 2026-12-28

### Changed
- `entity_action` now refuses to toggle a cover, such as a garage door.
  Toggling a closed door opens it, even if the caller meant to close it.
  Use `call_service_tool` with `cover.open_cover` or `cover.close_cover`
  ([#114]).

### Fixed
- `entity_action` now always uses the explicit `entity_id`. An `entity_id`
  inside `params` used to override it. The tool also accepts capitals in
  `action` and spaces around `action` and `entity_id`.
  Thanks to @zhaozhan110527-commits ([#112]).
- `list_automations` now reports Home Assistant's error message when a
  request fails. It used to return an empty list ([#115]).

## [0.10.0] - 2026-12-27

### Changed
- The server now refuses to start when `HA_URL` contains a username,
  password, query or fragment.
  Thanks to @zhaozhan110527-commits ([#107]).
- The server also refuses to start when `HA_URL` contains `@` anywhere,
  including in a path prefix. The startup error now lists what `HA_URL`
  can't contain ([#110]).

### Fixed
- `get_error_log` now returns an error when `lines` is zero or negative.
  It used to ignore the value and return the whole log.
  Thanks to @zhaozhan110527-commits ([#107]).
- `get_entities_by_area` now returns Home Assistant's error message when
  a request fails. It used to fail with
  `'str' object has no attribute 'get'`. Thanks to @hunar2006 ([#108]).
- The `domain` filter in `list_entities`, `get_entities_by_area` and
  `domain_summary_tool` now ignores case and surrounding spaces. A filter
  such as `Light` used to match nothing.
  Thanks to @zhaozhan110527-commits ([#109]).
- `get_history` now returns an error when `hours` is zero or negative.
  It used to report no state changes. `get_statistics` already failed for
  those values and now says why.
  Thanks to @zhaozhan110527-commits ([#109]).
- `list_entities` now fails with Home Assistant's own error message when a
  request fails. The message used to be buried in a validation error
  ([#110]).
- When `get_error_log` rejects `lines`, `filters_applied` now lists every
  filter that was passed ([#110]).

## [0.9.0] - 2026-12-25

### Added
- MCP annotations now give clients hints about whether each tool is
  read-only, destructive or idempotent. For example, `get_history` is marked
  read-only and `restart_ha` is marked destructive.
  Thanks to @epistemedeus ([#103]).

### Fixed
- Domain summaries, `list_automations`, `hass://entities` and
  `hass://entities/domain/{domain}` no longer stop at the first 100 entities.
  Thanks to @zhaozhan110527-commits ([#104]).
- Domain summaries now count all attributes when picking the 10 most
  frequent ones for `common_attributes` ([#104]).
- `list_automations` no longer returns an empty list when one automation
  lacks both `friendly_name` and `last_triggered` ([#104]).
- `get_history_range` and `get_statistics_range` now account for UTC offsets.
  A query for `12:00+02:00` used to fetch data for 12:00 UTC instead of
  10:00 UTC ([#104]).
- `restart_ha` now returns `success: true` when Home Assistant accepts a
  restart request. It used to report an error, which could lead a client
  to send the request again ([#105]).

## [0.8.2] - 2026-12-24

### Fixed
- The server now waits up to 30 seconds for each WebSocket reply from
  Home Assistant. A missing reply during a dashboard edit used to block
  all later edits to the same dashboard.
  Thanks to @zhaozhan110527-commits ([#101]).

### Security
- The server now masks `HA_TOKEN` in Home Assistant API results and
  automation traces, even with `redact_sensitive=False`. It masks
  `HA_TOKEN`, bearer tokens and Authorization header values in API and
  WebSocket error messages and in logs returned by `get_error_log`.
  Dashboard tools still return their own results and errors unmasked.
  Thanks to @zhaozhan110527-commits ([#100]).

## [0.8.1] - 2026-12-23

### Fixed
- `get_automation_trace` and `list_automation_traces` now redact sensitive
  values by default, as `get_automation_config` and `get_script_config`
  already did. A trace embeds the automation's config and the variables
  and service data each step ran with, so passwords, tokens, authorization
  headers and webhook IDs in it reached the LLM context unredacted. Pass
  `redact_sensitive=False` only when the raw values are explicitly needed.
  Thanks to @zhaozhan110527-commits ([#98]).

## [0.8.0] - 2026-12-22

### Added
- Read a script's sequence, fields and mode by entity ID with
  `get_script_config`, the scripts half of #31. It requires a Home
  Assistant admin token, resolves the script's configured key through
  the entity registry so renamed entity IDs still work, and redacts
  sensitive values by default.
  Thanks to @zhaozhan110527-commits ([#96]).

## [0.7.0] - 2026-12-20

### Added
- List recent automation runs with `list_automation_traces` and inspect each
  step of a run with `get_automation_trace`.
- Read an automation's triggers, conditions and actions by entity ID with
  `get_automation_config`. It requires a Home Assistant admin token and
  redacts sensitive values by default. Thanks to @zhaozhan110527-commits
  ([#93]).
- Test Jinja templates against live Home Assistant state with
  `render_template`. You can pass variables and see Jinja errors directly.
  Home Assistant requires an admin token for `/api/template`.
  Thanks to @cmmichael ([#70]).
- Set `limit` on history and statistics queries to sample the full time
  range and keep the last point. Both history tools also accept
  `attributes` to select which keys to keep or `attributes=[]` to omit
  them all. Thanks to @cmmichael ([#69]).
- Set `HASS_MCP_DISABLED_TOOLS` to a comma-separated list of tool names
  to disable them on both stdio and HTTP. Unknown names prevent startup.
  Thanks to @zhaozhan110527-commits ([#92]).

### Fixed
- Validate `HA_URL` and `HA_TOKEN` at startup. The token must contain at
  least 16 characters and no whitespace.

### Security
- Redact `HA_TOKEN`, bearer tokens and Authorization header values in logs.

## [0.6.4] - 2026-12-19

### Fixed
- Preserve the tagged package version in Docker release images.
- Entity search finds "kitchen ceiling light" when the entity is named
  "Kitchen Ceiling": a query with no match is retried without a trailing
  device-kind word (light, lamp, switch, fan, ...), limited to that domain.

## [0.6.3] - 2026-12-04

### Fixed
- Restore standard and detailed entity resources and report service call failures
  with `success: false` and the error message.

## [0.6.2] - 2026-11-20

### Fixed
- Validate Home Assistant identifiers before building REST paths.

## [0.6.1] - 2026-10-24

### Security
- Update certifi and the Docker image's CA certificates for GHSA-6q48-6c7w-9gw2.
- PyPI installations use the OS trust store; update your OS CA certificates.

### Fixed
- Error-log requests now use the shared TLS context, including OS-native
  in-house CAs and `SSL_CERT_FILE` overrides.

## [0.6.0] - 2026-08-06

### Added
- Live Lovelace dashboard editing over Home Assistant's WebSocket API. Thirteen
  new MCP tools can list, read, and update dashboards, cards, views, and
  sections, with dry-run previews and automatic backup and restore support.
  Storage-mode checks, strategy-dashboard handling, stale-snapshot detection,
  and per-dashboard write locks protect whole-config writes from unsupported
  modes and lost updates. Thanks to @cstosgale for building the feature and
  patiently working through the correctness review. ([#67])

## [0.5.0] - 2026-06-23

### Added
- Long-term statistics + date-range history tools. `get_statistics` /
  `get_statistics_range` hit HA's `recorder/statistics_during_period`
  over a new WebSocket client (`app/ws.py`), returning aggregated
  buckets (mean / min / max) that survive the recorder's short-term
  retention window — the right call for monthly / yearly trends or for
  high-frequency sensors where raw history is too verbose.
  `get_history_range` adds an explicit-window variant of the existing
  REST history tool. New dependency: `websockets>=13`. Supersedes
  [#30] — ported as a focused subset (statistics + history range only;
  automation traces and config validation deferred) with thanks to
  @rmaher001 for the original implementation.
- `get_error_log` accepts optional filter parameters: `level`,
  `integration`, `search_term`, and `lines`. Filters combine with AND
  semantics and are applied server-side after ANSI stripping; the
  returned `error_count`, `warning_count`, `integration_mentions`, and
  `total_lines` are computed over the filtered output so they always
  match what's returned. A new `filters_applied` field surfaces which
  filters were active. Supersedes [#34] — ported fresh against current
  master with thanks to @cstosgale for the original implementation.

## [0.4.1] - 2026-05-17

### Added
- Custom CA support for users running their own PKI (step-ca, smallstep,
  homelab OpenSSL). hass-mcp now verifies HTTPS against the OS-native
  trust store (macOS Keychain / Windows Cert Store / Linux
  ca-certificates) via [truststore](https://truststore.readthedocs.io/),
  and honors `SSL_CERT_FILE` for explicit overrides (the canonical
  Docker pattern: bind-mount the CA file, set the env var). Supersedes
  [#15] with a portable, defaults-safe mechanism — no `verify=False`
  fallback, no requests-specific `REQUESTS_CA_BUNDLE` shim.

## [0.4.0] - 2026-05-17

### Added
- Per-entity `area` field on `get_entity`, `list_entities`,
  `search_entities_tool`, and `system_overview`. Areas are resolved
  through HA's area registry (via `/api/template` with the
  `area_name(entity_id)` Jinja helper), which automatically falls back
  to the parent device's area when not set directly on the entity.
- New `get_entities_by_area` tool — list everything in a given room.
  Case-insensitive area match, optional domain filter.

### Fixed
- `system_overview` no longer reports every entity under a fake
  "Unknown" area. The previous code read `attributes.area_id` from
  `/api/states`, which HA never populates; entities without a real
  area are now bucketed under "Unassigned" and entities with one show
  their actual area name. ([#28])

## [0.3.0] - 2026-05-17

### Added
- Streamable HTTP transport. `hass-mcp --http` (or `python -m app --http`)
  runs the server as an MCP streamable HTTP endpoint at `/mcp` instead of
  stdio, enabling shared deployments behind MCP gateways, Smithery hosting,
  and direct integration from network-based MCP clients (LibreChat,
  OpenWebUI, custom). Stateless mode + JSON responses are enabled
  automatically when `--http` is set, suitable for horizontally-scaled
  hosts. Defaults bind to `127.0.0.1`; explicit `--host 0.0.0.0` required
  to expose externally. ([#23], supersedes [#33], thanks @robertlestak)
- End-to-end transport tests in `tests/test_transports.py` and
  `tests/test_docker.py` that spawn the real subprocess (and Docker
  container) and drive it through `stdio_client` / `streamable_http_client`
  — same wire-level clients Claude Desktop uses.

### Changed
- Bumped `mcp[cli]` from `>=1.4.1` to `>=1.27,<2`. Targets the current
  MCP spec (`2025-11-25`); 14-month leap, validated against the protocol
  harness from v0.2.0.

### Security
- HTTP transport ships with a prominent README warning about the auth
  gap. The MCP `2025-11-25` spec defines OAuth 2.1 as the canonical
  HTTP auth mechanism; first-class support is coming in a follow-up
  release. Until then, deploy behind a reverse proxy / VPN / localhost.

## [0.2.0] - 2026-05-16

### Fixed
- `call_service_tool` now returns a dict instead of the raw list from
  Home Assistant. Prevented Pydantic validation errors on services like
  `automation.reload` or `homeassistant.restart` that return `[]`.
  ([#29], thanks @brianegge)
- All 7 prompts now use `role: user` instead of the spec-invalid
  `role: system`. Prompts were unusable end-to-end before. ([#35])
- `get_error_log` now works on Home Assistant OS / Supervised
  installations by trying `/api/hassio/core/logs` first and falling
  back to `/api/error_log` for standalone HA. ANSI color codes are
  stripped and `homeassistant.components.X` integration labels are
  collapsed to `X`. (Thanks @JoeKarlsson, @darinlarimore)

### Added
- MCP protocol-level test harness (`tests/test_protocol.py`) using the
  official MCP SDK in-memory transport and `respx` for mocking the
  Home Assistant backend. Exercises tools, prompts, and resources
  through the real protocol layer rather than direct Python calls.

### Changed
- Release pipeline consolidated into a single tag-triggered workflow
  with OIDC trusted publishing to PyPI, PEP 740 build provenance
  attestations, multi-arch Docker images with sigstore provenance + SBOM,
  and automatic GitHub Release creation. Version is now derived from
  git tags via `hatch-vcs`.
- Docker Hub `:latest` now tracks the most recent tagged release only.
  Master HEAD is published as `:edge` for users who want to test
  unreleased changes.

## [0.1.3] - 2026-05-16

Validation release for the consolidated release pipeline. No functional
changes.

## [0.1.2] - 2026-05-16

Validation release for the new tag-driven release infrastructure
(`hatch-vcs` versioning, OIDC publishing, `:latest` decoupling). No
functional changes.

## [0.1.1] - 2025-08-05

### Fixed
- FastMCP initialization no longer passes the unsupported `capabilities`
  keyword. ([#19])

## [0.1.0] - 2025-07-13

Initial PyPI release.

[Unreleased]: https://github.com/voska/hass-mcp/compare/v0.12.3...HEAD
[0.12.3]: https://github.com/voska/hass-mcp/compare/v0.12.2...v0.12.3
[0.12.2]: https://github.com/voska/hass-mcp/compare/v0.12.1...v0.12.2
[0.12.1]: https://github.com/voska/hass-mcp/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/voska/hass-mcp/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/voska/hass-mcp/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/voska/hass-mcp/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/voska/hass-mcp/compare/v0.8.2...v0.9.0
[0.8.2]: https://github.com/voska/hass-mcp/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/voska/hass-mcp/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/voska/hass-mcp/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/voska/hass-mcp/compare/v0.6.4...v0.7.0
[0.6.4]: https://github.com/voska/hass-mcp/compare/v0.6.3...v0.6.4
[0.6.3]: https://github.com/voska/hass-mcp/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/voska/hass-mcp/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/voska/hass-mcp/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/voska/hass-mcp/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/voska/hass-mcp/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/voska/hass-mcp/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/voska/hass-mcp/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/voska/hass-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/voska/hass-mcp/compare/v0.1.3...v0.2.0
[0.1.3]: https://github.com/voska/hass-mcp/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/voska/hass-mcp/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/voska/hass-mcp/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/voska/hass-mcp/releases/tag/v0.1.0

[#15]: https://github.com/voska/hass-mcp/pull/15
[#19]: https://github.com/voska/hass-mcp/issues/19
[#23]: https://github.com/voska/hass-mcp/issues/23
[#28]: https://github.com/voska/hass-mcp/issues/28
[#29]: https://github.com/voska/hass-mcp/issues/29
[#30]: https://github.com/voska/hass-mcp/pull/30
[#33]: https://github.com/voska/hass-mcp/pull/33
[#34]: https://github.com/voska/hass-mcp/pull/34
[#35]: https://github.com/voska/hass-mcp/issues/35
[#67]: https://github.com/voska/hass-mcp/pull/67
[#69]: https://github.com/voska/hass-mcp/pull/69
[#70]: https://github.com/voska/hass-mcp/pull/70
[#92]: https://github.com/voska/hass-mcp/pull/92
[#93]: https://github.com/voska/hass-mcp/pull/93
[#96]: https://github.com/voska/hass-mcp/pull/96
[#98]: https://github.com/voska/hass-mcp/pull/98
[#100]: https://github.com/voska/hass-mcp/pull/100
[#101]: https://github.com/voska/hass-mcp/pull/101
[#103]: https://github.com/voska/hass-mcp/pull/103
[#104]: https://github.com/voska/hass-mcp/pull/104
[#105]: https://github.com/voska/hass-mcp/pull/105
[#107]: https://github.com/voska/hass-mcp/pull/107
[#108]: https://github.com/voska/hass-mcp/pull/108
[#109]: https://github.com/voska/hass-mcp/pull/109
[#110]: https://github.com/voska/hass-mcp/pull/110
[#112]: https://github.com/voska/hass-mcp/pull/112
[#113]: https://github.com/voska/hass-mcp/issues/113
[#114]: https://github.com/voska/hass-mcp/pull/114
[#115]: https://github.com/voska/hass-mcp/pull/115
[#116]: https://github.com/voska/hass-mcp/pull/116
[#118]: https://github.com/voska/hass-mcp/pull/118
[#119]: https://github.com/voska/hass-mcp/pull/119
[#121]: https://github.com/voska/hass-mcp/pull/121
[#123]: https://github.com/voska/hass-mcp/pull/123
[#124]: https://github.com/voska/hass-mcp/pull/124
