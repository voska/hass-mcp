"""Long-term data from VictoriaMetrics.

Home Assistant's recorder keeps raw history for a few days. When the InfluxDB
integration writes to VictoriaMetrics, years of data are available there. This module
maps a Home Assistant entity to its series and queries them with bounded output.

Series layout (InfluxDB line protocol ingested by VictoriaMetrics):
    metric name  ``<measurement>_<field>``, e.g. ``sensor.outdoor_temperature_value``
    labels       ``domain``, ``entity_id`` (without the domain), plus any tag attributes

The entity is matched on its ``domain`` and ``entity_id`` labels, so this works whatever
``measurement_attr`` the InfluxDB integration uses.
"""

import asyncio
import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from app import config
from app.core.client import enforce_read_only
from app.core.timeutil import parse_duration, parse_time, to_iso

logger = logging.getLogger(__name__)

NOT_CONFIGURED = (
    "VictoriaMetrics is not configured. Set VM_URL (for example http://homeassistant:8428) "
    "to query long-term data."
)

NO_DATA = (
    "No long-term data for {entity_id} in VictoriaMetrics. The entity may be outside the "
    "domains the InfluxDB integration exports, or excluded by its filters."
)

# Aggregations offered to callers, mapped to MetricsQL rollup functions.
AGGREGATIONS = {
    "avg": "avg_over_time",
    "min": "min_over_time",
    "max": "max_over_time",
    "last": "last_over_time",
    "first": "first_over_time",
    "median": "median_over_time",
    "count": "count_over_time",
    "change": "delta",
    "increase": "increase",
}

# Bucket sizes the automatic step is rounded up to, in seconds.
_NICE_STEPS = [
    60,
    300,
    900,
    1800,
    3600,
    2 * 3600,
    6 * 3600,
    12 * 3600,
    86400,
    7 * 86400,
    30 * 86400,
]

# Home Assistant only writes on state changes. For a time-weighted average the last
# value is carried forward for at most this long.
_CARRY_FORWARD = "7d"
_MAX_RAW_SERIES = 20

_client: httpx.AsyncClient | None = None


class MetricsError(Exception):
    """A VictoriaMetrics query could not be answered."""


def is_configured() -> bool:
    """Return True when a VictoriaMetrics URL is set."""
    return bool(config.VM_URL)


def _safe_url() -> str:
    """Return VM_URL without credentials or query string, for messages and logs."""
    parts = urlsplit(config.VM_URL)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return f"{parts.scheme}://{host}{parts.path}"


async def _get_client() -> httpx.AsyncClient:
    """Return the shared HTTP client for VictoriaMetrics."""
    global _client
    if _client is None:
        auth = None
        headers = {}
        if config.VM_TOKEN:
            headers["Authorization"] = f"Bearer {config.VM_TOKEN}"
        elif config.VM_USERNAME:
            auth = httpx.BasicAuth(config.VM_USERNAME, config.VM_PASSWORD)
        _client = httpx.AsyncClient(
            timeout=config.VM_TIMEOUT,
            auth=auth,
            headers=headers,
            verify=config.get_ssl_verify_value(),
            event_hooks={"request": [enforce_read_only]},
        )
    return _client


async def cleanup_metrics_client() -> None:
    """Close the VictoriaMetrics HTTP client."""
    global _client
    if _client:
        await _client.aclose()
        _client = None


async def _get(path: str, params: dict[str, Any]) -> Any:
    """Call a VictoriaMetrics query endpoint and return its ``data``.

    Raises:
        MetricsError: If VictoriaMetrics is not configured, unreachable or rejects the query.
    """
    if not is_configured():
        raise MetricsError(NOT_CONFIGURED)
    client = await _get_client()
    try:
        response = await client.get(f"{config.VM_URL}{path}", params=params)
    except httpx.TimeoutException as e:
        raise MetricsError(
            "VictoriaMetrics did not answer in time. Narrow the time range or use a larger step."
        ) from e
    except httpx.RequestError as e:
        raise MetricsError(f"Cannot reach VictoriaMetrics at {_safe_url()}: {e}") from e

    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400 or body.get("status") == "error":
        detail = body.get("error") or response.text[:300]
        raise MetricsError(f"VictoriaMetrics rejected the query: {detail}")
    return body.get("data")


def _quote(value: str) -> str:
    """Escape a label value for a MetricsQL selector."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def split_entity_id(entity_id: str) -> tuple[str, str]:
    """Split ``domain.object_id``.

    Raises:
        MetricsError: If the entity ID has no domain.
    """
    domain, _, object_id = entity_id.partition(".")
    if not domain or not object_id:
        raise MetricsError(f"Invalid entity_id '{entity_id}'. Expected domain.object_id.")
    return domain, object_id


def _field_of(metric_name: str, entity_id: str, object_id: str) -> str:
    """Derive the field (``value``, ``temperature``, ...) from a metric name."""
    for prefix in (f"{entity_id}_", f"{object_id}_"):
        if metric_name.startswith(prefix):
            return metric_name[len(prefix) :]
    # measurement is not the entity ID (e.g. the unit): the field follows the last "_".
    return metric_name.rsplit("_", 1)[-1]


async def list_entity_fields(entity_id: str) -> dict[str, Any]:
    """List the series VictoriaMetrics holds for an entity.

    Args:
        entity_id: Home Assistant entity ID, e.g. ``sensor.outdoor_temperature``.

    Returns:
        Dictionary with the numeric ``fields`` (``value`` is the entity state, the others
        are attributes), the text fields that cannot be aggregated, and the labels.
    """
    domain, object_id = split_entity_id(entity_id)
    selector = f'{{domain="{_quote(domain)}",entity_id="{_quote(object_id)}"}}'
    start = datetime.now(UTC) - timedelta(days=365 * 20)
    series = await _get("/api/v1/series", {"match[]": selector, "start": int(start.timestamp())})

    fields: dict[str, str] = {}
    text_fields: set[str] = set()
    labels: dict[str, str] = {}
    for item in series or []:
        name = item.get("__name__", "")
        field = _field_of(name, entity_id, object_id)
        if field.endswith("_str") or field == "state":
            text_fields.add(field)
            continue
        fields[field] = name
        if not labels or field == "value":
            labels = {
                k: v for k, v in item.items() if k not in ("__name__", "domain", "entity_id", "db")
            }
    return {
        "entity_id": entity_id,
        "fields": dict(sorted(fields.items())),
        "text_fields": sorted(text_fields),
        "labels": labels,
    }


async def resolve_series(entity_id: str, field: str = "value") -> tuple[str, dict[str, str]]:
    """Find the selector for one field of an entity.

    Returns:
        ``(selector, labels)``.

    Raises:
        MetricsError: If the entity or the field has no series.
    """
    info = await list_entity_fields(entity_id)
    fields = info["fields"]
    if not fields:
        raise MetricsError(NO_DATA.format(entity_id=entity_id))
    if field not in fields:
        raise MetricsError(
            f"{entity_id} has no '{field}' series. Available fields: {', '.join(fields)}."
        )
    domain, object_id = split_entity_id(entity_id)
    selector = (
        f'{{__name__="{_quote(fields[field])}",domain="{_quote(domain)}",'
        f'entity_id="{_quote(object_id)}"}}'
    )
    return selector, info["labels"]


def choose_step(start: datetime, end: datetime, step: str | None = None) -> int:
    """Pick a bucket size in seconds that keeps the answer under VM_MAX_POINTS.

    Args:
        start: Start of the range.
        end: End of the range.
        step: Requested bucket size (``1h``, ``1d``, ``1w``, ``30d``); enlarged if it would
            return too many points.
    """
    span = max((end - start).total_seconds(), 60.0)
    max_points = max(config.VM_MAX_POINTS, 1)
    minimum = span / max_points
    if step:
        requested = parse_duration(step).total_seconds()
        if requested >= minimum:
            return int(requested)
    for candidate in _NICE_STEPS:
        if candidate >= minimum:
            return candidate
    return int(minimum) + 1


def _rollup(selector: str, aggregation: str, window_seconds: int) -> str:
    """Build the MetricsQL expression aggregating a selector over a window."""
    if aggregation not in AGGREGATIONS:
        raise MetricsError(
            f"Invalid aggregation '{aggregation}'. Valid: {', '.join(AGGREGATIONS)}."
        )
    function = AGGREGATIONS[aggregation]
    if aggregation in ("avg", "median"):
        # Time-weighted: sample the carried-forward value at a regular resolution.
        resolution = max(window_seconds // 60, 60)
        return (
            f"{function}(last_over_time({selector}[{_CARRY_FORWARD}])"
            f"[{window_seconds}s:{resolution}s])"
        )
    return f"{function}({selector}[{window_seconds}s])"


def _round(value: float) -> float:
    """Round to a readable precision."""
    return round(value, 3)


def _parse_range(start_time: str | None, end_time: str | None) -> tuple[datetime, datetime]:
    """Parse and validate a time range (default: the last 30 days)."""
    try:
        end = parse_time(end_time)
        start = parse_time(start_time, default=end - timedelta(days=30))
    except ValueError as e:
        raise MetricsError(str(e)) from e
    if start >= end:
        raise MetricsError("start_time must be before end_time.")
    return start, end


async def query_entity(
    entity_id: str,
    start_time: str | None = None,
    end_time: str | None = None,
    aggregation: str = "avg",
    step: str | None = None,
    field: str = "value",
) -> dict[str, Any]:
    """Query the long-term series of an entity, aggregated in buckets.

    Args:
        entity_id: Home Assistant entity ID.
        start_time: ISO date or look-back (``30d``, ``6m``, ``1y``). Default: 30 days ago.
        end_time: ISO date or look-back. Default: now.
        aggregation: One of avg, min, max, last, first, median, count, change, increase.
        step: Bucket size (``1h``, ``1d``, ``1w``, ``30d``). Default: chosen automatically.
        field: ``value`` for the entity state, or an attribute name.

    Returns:
        Dictionary with the points (bucket start time and value) and a summary.
    """
    start, end = _parse_range(start_time, end_time)
    selector, labels = await resolve_series(entity_id, field)
    step_seconds = choose_step(start, end, step)
    expression = _rollup(selector, aggregation, step_seconds)

    # Each point covers the window ending at its timestamp.
    data = await _get(
        "/api/v1/query_range",
        {
            "query": expression,
            "start": int(start.timestamp()) + step_seconds,
            "end": int(end.timestamp()),
            "step": step_seconds,
            "nocache": 1,
        },
    )
    values = (data or {}).get("result", [])
    raw_points = values[0]["values"] if values else []
    points: list[dict[str, Any]] = [
        {
            "time": to_iso(datetime.fromtimestamp(float(ts) - step_seconds, UTC)),
            "value": _round(float(value)),
        }
        for ts, value in raw_points
        if math.isfinite(float(value))
    ]
    numbers: list[float] = [p["value"] for p in points]
    result: dict[str, Any] = {
        "entity_id": entity_id,
        "field": field,
        "aggregation": aggregation,
        "unit": labels.get("unit_of_measurement"),
        "start_time": to_iso(start),
        "end_time": to_iso(end),
        "step_seconds": step_seconds,
        "count": len(points),
        "points": points,
    }
    if step and parse_duration(step).total_seconds() < step_seconds:
        result["note"] = (
            f"Step enlarged to {step_seconds}s to stay under {config.VM_MAX_POINTS} points. "
            f"Narrow the time range for finer buckets."
        )
    if numbers:
        result["summary"] = {
            "min": min(numbers),
            "max": max(numbers),
            "mean": _round(sum(numbers) / len(numbers)),
            "first": numbers[0],
            "last": numbers[-1],
        }
    else:
        result["note"] = "No data in this time range."
    return result


async def _period_summary(selector: str, start: datetime, end: datetime) -> dict[str, Any]:
    """Compute avg, min and max of a selector over one period."""
    window = int((end - start).total_seconds())
    names = ("avg", "min", "max")
    answers = await asyncio.gather(
        *[
            _get(
                "/api/v1/query",
                {
                    "query": _rollup(selector, name, window),
                    "time": int(end.timestamp()),
                    "nocache": 1,
                },
            )
            for name in names
        ]
    )
    summary: dict[str, Any] = {"start_time": to_iso(start), "end_time": to_iso(end)}
    for name, answer in zip(names, answers, strict=True):
        result = (answer or {}).get("result", [])
        summary[name] = _round(float(result[0]["value"][1])) if result else None
    return summary


async def compare_periods(
    entity_id: str,
    period_a_start: str,
    period_a_end: str,
    period_b_start: str,
    period_b_end: str,
    field: str = "value",
) -> dict[str, Any]:
    """Compare an entity over two periods (average, minimum, maximum).

    Args:
        entity_id: Home Assistant entity ID.
        period_a_start: Start of the first period (ISO date or look-back).
        period_a_end: End of the first period.
        period_b_start: Start of the second period.
        period_b_end: End of the second period.
        field: ``value`` for the entity state, or an attribute name.

    Returns:
        Dictionary with both summaries and the difference ``b - a``.
    """
    start_a, end_a = _parse_range(period_a_start, period_a_end)
    start_b, end_b = _parse_range(period_b_start, period_b_end)
    selector, labels = await resolve_series(entity_id, field)
    period_a, period_b = await asyncio.gather(
        _period_summary(selector, start_a, end_a),
        _period_summary(selector, start_b, end_b),
    )
    difference = {
        name: (
            _round(period_b[name] - period_a[name])
            if period_a[name] is not None and period_b[name] is not None
            else None
        )
        for name in ("avg", "min", "max")
    }
    return {
        "entity_id": entity_id,
        "field": field,
        "unit": labels.get("unit_of_measurement"),
        "period_a": period_a,
        "period_b": period_b,
        "difference_b_minus_a": difference,
    }


async def query_raw(
    query: str,
    start_time: str | None = None,
    end_time: str | None = None,
    step: str | None = None,
) -> dict[str, Any]:
    """Run a MetricsQL / PromQL range query.

    Args:
        query: The expression.
        start_time: ISO date or look-back. Default: 30 days ago.
        end_time: ISO date or look-back. Default: now.
        step: Bucket size. Default: chosen automatically.

    Returns:
        Dictionary with up to 20 series, each with its labels and points.
    """
    start, end = _parse_range(start_time, end_time)
    step_seconds = choose_step(start, end, step)
    data = await _get(
        "/api/v1/query_range",
        {
            "query": query,
            "start": int(start.timestamp()),
            "end": int(end.timestamp()),
            "step": step_seconds,
            "nocache": 1,
        },
    )
    all_series = (data or {}).get("result", [])
    series = [
        {
            "metric": item.get("metric", {}),
            "points": [
                {"time": to_iso(datetime.fromtimestamp(float(ts), UTC)), "value": _round(float(v))}
                for ts, v in item.get("values", [])
                if math.isfinite(float(v))
            ],
        }
        for item in all_series[:_MAX_RAW_SERIES]
    ]
    result: dict[str, Any] = {
        "query": query,
        "start_time": to_iso(start),
        "end_time": to_iso(end),
        "step_seconds": step_seconds,
        "series_count": len(all_series),
        "series": series,
    }
    if len(all_series) > _MAX_RAW_SERIES:
        result["note"] = (
            f"{len(all_series)} series matched; only the first {_MAX_RAW_SERIES} are returned. "
            f"Narrow the selector or aggregate."
        )
    return result
