"""Time helpers shared by history, statistics and metrics tools."""

import re
from datetime import UTC, datetime, timedelta

# Seconds per unit for relative times and durations.
_UNIT_SECONDS = {
    "s": 1,
    "min": 60,
    "h": 3600,
    "d": 86400,
    "w": 7 * 86400,
    "m": 30 * 86400,
    "mo": 30 * 86400,
    "y": 365 * 86400,
}
_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|min|h|d|w|mo|m|y)\s*$", re.IGNORECASE)


def parse_duration(value: str) -> timedelta:
    """Parse a duration such as ``30min``, ``12h``, ``7d``, ``2w``, ``6m`` or ``1y``.

    ``m`` is a month (30 days); minutes are written ``min``.

    Raises:
        ValueError: If the text is not a duration.
    """
    match = _DURATION_RE.match(str(value))
    if not match:
        raise ValueError(
            f"Invalid duration '{value}'. Use a number and a unit: s, min, h, d, w, m (month), y."
        )
    amount, unit = float(match.group(1)), match.group(2).lower()
    return timedelta(seconds=amount * _UNIT_SECONDS[unit])


def parse_time(value: str | None, default: datetime | None = None) -> datetime:
    """Parse a point in time.

    Accepts an ISO 8601 date or datetime (UTC when no offset is given), ``now``, or a
    look-back from now such as ``24h``, ``30d`` or ``1y``.

    Args:
        value: The text to parse.
        default: Returned when ``value`` is empty. Defaults to now.

    Raises:
        ValueError: If the text is neither a date nor a duration.
    """
    now = datetime.now(UTC)
    if value is None or not str(value).strip():
        return default or now
    text = str(value).strip()
    if text.lower() == "now":
        return now
    if _DURATION_RE.match(text):
        return now - parse_duration(text)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError(
            f"Invalid time '{value}'. Use an ISO date (2026-01-31 or 2026-01-31T08:00:00Z) "
            f"or a look-back such as 24h, 30d, 6m, 1y."
        ) from e
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def to_iso(moment: datetime) -> str:
    """Format a datetime as a UTC ISO 8601 string ending in ``Z``."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
