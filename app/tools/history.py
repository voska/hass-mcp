"""History MCP tool: one entry point that picks the right data source for the range."""

import logging
from datetime import timedelta
from typing import Any

from app.api import history, metrics
from app.core.readonly import ReadOnlyError
from app.core.websocket import HassWebSocketError

logger = logging.getLogger(__name__)

SOURCES = ("auto", "history", "statistics", "metrics")


async def get_history(
    entity_id: str,
    start_time: str | None = None,
    end_time: str | None = None,
    source: str = "auto",
    period: str | None = None,
    aggregation: str = "avg",
    field: str = "value",
    limit: int = history.DEFAULT_HISTORY_LIMIT,
) -> dict[str, Any]:
    """
    Get the past values of an entity, from the last minutes to several years back.

    Args:
        entity_id: The entity ID, e.g. "sensor.outdoor_temperature".
        start_time: ISO date ("2026-01-31", "2026-01-31T08:00:00Z") or a look-back from now
            ("24h", "7d", "6m", "1y"; "m" is a month, minutes are "min"). Default: 24h ago.
        end_time: Same formats. Default: now.
        source: Where to read from:
            - "auto" (default): raw history for ranges up to 10 days, otherwise
              VictoriaMetrics when it is configured and has the entity, otherwise the
              recorder's long-term statistics.
            - "history": every recorded state change. Purged after a few days.
            - "statistics": the recorder's long-term statistics (kept forever, only for
              entities with a state_class). Counters such as energy have sum/change.
            - "metrics": VictoriaMetrics (requires VM_URL).
        period: Bucket size. For "statistics": 5minute, hour, day, week, month.
            For "metrics": a duration such as "1h", "1d", "1w". Default: automatic.
        aggregation: For "metrics" only: avg, min, max, last, first, median, count,
            change, increase.
        field: For "metrics" only: "value" (the state) or an attribute name.
        limit: For "history" only: maximum number of state changes returned.

    Returns:
        A dictionary with a "source" key saying where the data came from, and the rows
        ("states", "statistics" or "points").

    Examples:
        entity_id="binary_sensor.front_door", start_time="24h" - recent state changes
        entity_id="sensor.outdoor_temperature", start_time="1y", period="month"
        entity_id="sensor.energy_total", start_time="2026-01-01", end_time="2026-07-01",
            source="statistics", period="month"
    """
    if source not in SOURCES:
        return {"error": f"Invalid source '{source}'. Valid: {', '.join(SOURCES)}."}

    try:
        start, end = history.parse_range(start_time, end_time, timedelta(hours=24))
        chosen = source
        fallback_reason = None
        if source == "auto":
            if end - start <= history.HISTORY_MAX_SPAN:
                chosen = "history"
            elif metrics.is_configured():
                chosen = "metrics"
            else:
                chosen = "statistics"

        if chosen == "metrics":
            try:
                step = period if period not in history.STATISTIC_PERIODS else None
                result = await metrics.query_entity(
                    entity_id, start_time, end_time, aggregation, step, field
                )
                return {"source": "metrics", **result}
            except metrics.MetricsError as e:
                if source != "auto":
                    return {"error": str(e)}
                fallback_reason = str(e)
                chosen = "statistics"

        if chosen == "statistics":
            stat_period = period if period in history.STATISTIC_PERIODS else None
            result = await history.get_long_term_statistics(
                entity_id, start_time, end_time, stat_period
            )
            if fallback_reason:
                result["fallback_reason"] = fallback_reason
            return result

        return await history.get_history_range(entity_id, start_time, end_time, limit)
    except (ValueError, HassWebSocketError, ReadOnlyError) as e:
        return {"error": str(e)}
    except Exception as e:
        logger.error(f"Error getting history for {entity_id}: {e}")
        return {"error": f"Failed to get history: {e}"}
