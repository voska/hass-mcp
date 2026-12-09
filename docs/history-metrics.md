# History & Long-Term Data

Home Assistant keeps data in several places with different retention. The `get_history`
tool reads from the right one for the range you ask for.

| Source | Contains | Retention |
|--------|----------|-----------|
| `history` | Every state change | A few days (`purge_keep_days`, 10 by default) |
| `statistics` | Hourly mean/min/max, or sum for counters | Forever, for entities with a `state_class` |
| `metrics` | Whatever the InfluxDB integration exports to VictoriaMetrics | Your VictoriaMetrics retention (often years) |

## `get_history`

```
get_history(entity_id, start_time="24h", end_time=None, source="auto",
            period=None, aggregation="avg", field="value", limit=200)
```

- `start_time` / `end_time`: an ISO date (`2026-01-31`, `2026-01-31T08:00:00Z`) or a
  look-back from now (`24h`, `7d`, `6m`, `1y`). `m` is a month; minutes are `min`.
- `source="auto"` (default) uses raw history up to 10 days, then VictoriaMetrics when it
  is configured and has the entity, otherwise the recorder's long-term statistics.
- `period`: `5minute`, `hour`, `day`, `week`, `month` for statistics; a duration such as
  `1h`, `1d`, `1w` for metrics. Chosen automatically when omitted.

Every answer has a `source` key saying where the data came from.

**Examples**

- "When did the front door open today?" → `entity_id="binary_sensor.front_door"`
- "Monthly outdoor temperature over the last year" →
  `entity_id="sensor.outdoor_temperature", start_time="1y", period="month"`
- "Energy used per month in the first half of 2026" →
  `entity_id="sensor.energy_total", start_time="2026-01-01", end_time="2026-07-01", source="statistics", period="month"`

## VictoriaMetrics: `get_metrics`

If the [InfluxDB integration](https://www.home-assistant.io/integrations/influxdb/) writes
to VictoriaMetrics, set its URL to query years of data:

```bash
export VM_URL=http://homeassistant.local:8428
# Optional authentication
export VM_USERNAME=user VM_PASSWORD=secret   # or VM_TOKEN=...
```

| Action | Purpose |
|--------|---------|
| `query` (default) | Values of an entity over a range, aggregated in buckets |
| `compare` | Average, minimum and maximum over two periods, and the difference |
| `fields` | Series available for an entity: `value` is the state, the others are numeric attributes |
| `raw` | A MetricsQL / PromQL expression |

Aggregations: `avg` (time-weighted), `min`, `max`, `last`, `first`, `median`, `count`,
`change`, `increase`.

**Examples**

- `get_metrics(entity_id="sensor.outdoor_temperature", start_time="1y", step="30d")`
- `get_metrics(action="compare", entity_id="sensor.power", start_time="2025-11-01", end_time="2025-12-01", compare_start_time="2026-11-01", compare_end_time="2026-12-01")`
- `get_metrics(action="fields", entity_id="climate.living_room")`

### How entities map to series

The InfluxDB integration writes one series per numeric field, named
`<measurement>_<field>`, with the labels `domain` and `entity_id` (without the domain).
The server finds an entity by those two labels, so it works with any `measurement_attr`.

### Things to know

- Answers hold at most `VM_MAX_POINTS` points (200 by default). A step that would return
  more is enlarged, and the answer says so.
- Binary entities are stored as 1 and 0: their average is the share of time spent on.
- Home Assistant writes on state changes only. `avg` and `median` carry the last value
  forward (up to 7 days) so they are weighted by time, not by number of changes.
- Only the domains and entities the InfluxDB integration exports are available.
- VictoriaMetrics has no authentication by default. Keep its port on a trusted network.
