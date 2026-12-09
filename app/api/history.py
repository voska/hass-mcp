"""History and long-term statistics from Home Assistant's recorder.

Two sources live in the recorder:

- **History**: every state change, kept for ``purge_keep_days`` (10 days by default).
- **Statistics**: hourly aggregates (mean/min/max, or sum for counters) kept forever, for
  entities that have a ``state_class``.

A third source, VictoriaMetrics, is handled by ``app.api.metrics``.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import HA_URL, get_ha_headers
from app.core.client import get_client
from app.core.timeutil import parse_time, to_iso
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

STATISTIC_PERIODS = ("5minute", "hour", "day", "week", "month")
# Past this span, raw history is usually purged and aggregates are the right answer.
HISTORY_MAX_SPAN = timedelta(days=10)
DEFAULT_HISTORY_LIMIT = 200


def parse_range(
    start_time: str | None, end_time: str | None, default_span: timedelta
) -> tuple[datetime, datetime]:
    """Parse a time range.

    Raises:
        ValueError: If a bound is invalid or the range is empty.
    """
    end = parse_time(end_time)
    start = parse_time(start_time, default=end - default_span)
    if start >= end:
        raise ValueError("start_time must be before end_time.")
    return start, end


def choose_period(start: datetime, end: datetime) -> str:
    """Pick a statistics period that keeps the number of rows readable."""
    span = end - start
    if span <= timedelta(days=7):
        return "hour"
    if span <= timedelta(days=180):
        return "day"
    if span <= timedelta(days=3 * 365):
        return "week" if span <= timedelta(days=365) else "month"
    return "month"


async def get_history_range(
    entity_id: str,
    start_time: str | None = None,
    end_time: str | None = None,
    limit: int = DEFAULT_HISTORY_LIMIT,
) -> dict[str, Any]:
    """Get the recorded state changes of an entity between two dates.

    Args:
        entity_id: The entity ID.
        start_time: ISO date or look-back (``24h``, ``7d``). Default: 24 hours ago.
        end_time: ISO date or look-back. Default: now.
        limit: Maximum number of state changes returned (the most recent ones).

    Returns:
        Dictionary with the states, the total count and whether the list was truncated.
    """
    start, end = parse_range(start_time, end_time, timedelta(hours=24))
    client = await get_client()
    response = await client.get(
        f"{HA_URL}/api/history/period/{to_iso(start)}",
        headers=get_ha_headers(),
        params={
            "filter_entity_id": entity_id,
            "end_time": to_iso(end),
            "minimal_response": "true",
            "no_attributes": "true",
        },
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload[0] if payload and isinstance(payload[0], list) else []
    states = [{"state": row.get("state"), "last_changed": row.get("last_changed")} for row in rows]
    total = len(states)
    limit = max(int(limit), 1)
    result: dict[str, Any] = {
        "entity_id": entity_id,
        "source": "history",
        "start_time": to_iso(start),
        "end_time": to_iso(end),
        "total_count": total,
        "count": min(total, limit),
        "truncated": total > limit,
        "states": states[-limit:],
    }
    if total > limit:
        result["note"] = (
            f"{total} state changes; only the {limit} most recent are returned. "
            f"Narrow the range, raise limit, or use an aggregated source."
        )
    elif total == 0:
        result["note"] = (
            "No history in this range. The recorder purges history after a few days "
            "(10 by default); use source='statistics' or 'metrics' for older data."
        )
    return result


async def get_long_term_statistics(
    entity_id: str,
    start_time: str | None = None,
    end_time: str | None = None,
    period: str | None = None,
) -> dict[str, Any]:
    """Get the recorder's long-term statistics for an entity.

    Args:
        entity_id: Entity (statistic) ID. The entity needs a ``state_class``.
        start_time: ISO date or look-back (``30d``, ``6m``, ``1y``). Default: 30 days ago.
        end_time: ISO date or look-back. Default: now.
        period: ``5minute``, ``hour``, ``day``, ``week`` or ``month``. Default: chosen from
            the range. ``5minute`` only exists for the last 10 days.

    Returns:
        Dictionary with one row per period: mean/min/max for measurements, and
        sum/change for counters such as energy.
    """
    start, end = parse_range(start_time, end_time, timedelta(days=30))
    if period is None:
        period = choose_period(start, end)
    if period not in STATISTIC_PERIODS:
        raise ValueError(f"Invalid period '{period}'. Valid: {', '.join(STATISTIC_PERIODS)}.")

    data = await ws_command(
        "recorder/statistics_during_period",
        start_time=to_iso(start),
        end_time=to_iso(end),
        statistic_ids=[entity_id],
        period=period,
        types=["mean", "min", "max", "sum", "change", "state"],
    )
    rows = (data or {}).get(entity_id, [])
    statistics = []
    for row in rows:
        entry: dict[str, Any] = {"start": _row_time(row.get("start"))}
        for key in ("mean", "min", "max", "sum", "change", "state"):
            value = row.get(key)
            if value is not None:
                entry[key] = round(value, 3) if isinstance(value, float) else value
        statistics.append(entry)

    result: dict[str, Any] = {
        "entity_id": entity_id,
        "source": "statistics",
        "period": period,
        "start_time": to_iso(start),
        "end_time": to_iso(end),
        "count": len(statistics),
        "statistics": statistics,
    }
    if not statistics:
        result["note"] = (
            "No long-term statistics for this entity in this range. Only entities with a "
            "state_class (measurement, total, total_increasing) have statistics."
        )
    return result


def _row_time(value: Any) -> Any:
    """Convert a statistics timestamp (Unix milliseconds) to an ISO string."""
    if isinstance(value, (int, float)):
        return to_iso(datetime.fromtimestamp(value / 1000, UTC))
    return value


async def list_statistic_ids(statistic_type: str | None = None) -> list[dict[str, Any]]:
    """List the entities that have long-term statistics.

    Args:
        statistic_type: Optional filter, ``mean`` or ``sum``.

    Returns:
        List of statistic descriptions (id, unit, whether it has mean and sum).
    """
    data = await ws_command("recorder/list_statistic_ids", statistic_type=statistic_type)
    return [
        {
            "statistic_id": item.get("statistic_id"),
            "name": item.get("name"),
            "unit": item.get("statistics_unit_of_measurement")
            or item.get("display_unit_of_measurement"),
            "has_mean": item.get("has_mean"),
            "has_sum": item.get("has_sum"),
            "source": item.get("source"),
        }
        for item in data or []
    ]
