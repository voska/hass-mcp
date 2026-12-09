"""VictoriaMetrics MCP tool: long-term data beyond the recorder's retention."""

import logging
from typing import Any

from app.api import metrics

logger = logging.getLogger(__name__)

ACTIONS = ("query", "compare", "fields", "raw")


async def get_metrics(
    action: str = "query",
    entity_id: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    aggregation: str = "avg",
    step: str | None = None,
    field: str = "value",
    compare_start_time: str | None = None,
    compare_end_time: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """
    Query long-term data stored in VictoriaMetrics (years of history), when the Home
    Assistant InfluxDB integration exports to it. Requires VM_URL.

    Args:
        action: What to do:
            - "query" (default): values of an entity over a range, aggregated in buckets.
            - "compare": average/min/max of an entity over two periods and the difference
              (period A = start_time..end_time, period B = compare_start_time..compare_end_time).
            - "fields": list the series available for an entity ("value" is the state,
              the others are numeric attributes such as "current_temperature").
            - "raw": run a MetricsQL/PromQL expression (advanced).
        entity_id: The entity ID (required except for "raw").
        start_time: ISO date or look-back ("30d", "6m", "1y"). Default: 30 days ago.
        end_time: ISO date or look-back. Default: now.
        aggregation: avg (time-weighted), min, max, last, first, median, count (number of
            recorded changes), change, increase (for counters such as energy).
        step: Bucket size ("1h", "1d", "1w", "30d"). Default: automatic, at most 200 points.
        field: "value" or an attribute name from action="fields".
        compare_start_time: Start of period B (action="compare").
        compare_end_time: End of period B (action="compare").
        query: MetricsQL expression (action="raw").

    Returns:
        A dictionary with the points and a summary, or an "error" key.

    Examples:
        entity_id="sensor.outdoor_temperature", start_time="1y", step="30d" - monthly average
        entity_id="binary_sensor.heating", start_time="30d", step="1d" - share of time on per day
        action="compare", entity_id="sensor.power", start_time="2025-11-01",
            end_time="2025-12-01", compare_start_time="2026-11-01", compare_end_time="2026-12-01"
        action="fields", entity_id="climate.living_room"

    Note:
        Binary entities are stored as 1 (on) and 0 (off): their average is the share of
        time spent on. Only the domains exported by the InfluxDB integration are available.
    """
    if action not in ACTIONS:
        return {"error": f"Invalid action '{action}'. Valid: {', '.join(ACTIONS)}."}

    try:
        if action == "raw":
            if not query:
                return {"error": "query is required for action='raw'."}
            return await metrics.query_raw(query, start_time, end_time, step)

        if not entity_id:
            return {"error": f"entity_id is required for action='{action}'."}
        if action == "fields":
            info = await metrics.list_entity_fields(entity_id)
            if not info["fields"] and not info["text_fields"]:
                return {"error": metrics.NO_DATA.format(entity_id=entity_id)}
            return info
        if action == "compare":
            if not (start_time and end_time and compare_start_time and compare_end_time):
                return {
                    "error": "action='compare' needs start_time, end_time, "
                    "compare_start_time and compare_end_time."
                }
            return await metrics.compare_periods(
                entity_id, start_time, end_time, compare_start_time, compare_end_time, field
            )
        return await metrics.query_entity(entity_id, start_time, end_time, aggregation, step, field)
    except metrics.MetricsError as e:
        return {"error": str(e)}
    except Exception as e:
        logger.error(f"Error querying metrics: {e}")
        return {"error": f"Failed to query metrics: {e}"}
