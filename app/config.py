import logging
import os
import re
from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import urlparse

# Home Assistant configuration
HA_URL: str = os.environ.get("HA_URL", "http://localhost:8123").rstrip("/")
HA_TOKEN: str = os.environ.get("HA_TOKEN", "")

# Directory where dashboard (Lovelace) configs are backed up before any save.
# Override with HASS_MCP_BACKUP_DIR. NOTE: when running in Docker, mount a
# volume at this path — otherwise backups live only in the container's
# filesystem and are lost when the container is recreated.
HASS_MCP_BACKUP_DIR: str = os.environ.get(
    "HASS_MCP_BACKUP_DIR",
    os.path.join(os.path.expanduser("~"), ".hass-mcp", "dashboard-backups"),
)


def parse_disabled_tools(value: str) -> tuple[str, ...]:
    """Parse HASS_MCP_DISABLED_TOOLS: a comma-separated list of tool names.

    Whitespace around names is ignored, empty entries are skipped, and
    duplicates are dropped keeping first-seen order. An empty value disables
    nothing, leaving the default tool set unchanged. Names are not validated
    here — the server checks them against its registered tools at startup.
    """
    names: list[str] = []
    for part in value.split(","):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


MIN_TOKEN_LENGTH = 16
REDACTED = "***"
_SPACE = r"(?:\s|%20)"  # resource URIs arrive percent-encoded
_BEARER = re.compile(rf"(Bearer{_SPACE}+)[\w\-.~+/]+=*", re.IGNORECASE)
_AUTHORIZATION = re.compile(
    rf"""(authorization['"]?{_SPACE}*(?:[:=]|%3A){_SPACE}*['"]?(?:[A-Za-z][\w-]*{_SPACE}+)?)[^\r\n'"]+""",
    re.IGNORECASE,
)


def validate_config() -> None:
    """Fail fast on a malformed HA_URL or HA_TOKEN, before any request is made."""
    try:
        parsed = urlparse(HA_URL)
        # Reject userinfo/query/fragment: every request appends "/api/..."
        # to HA_URL, so a query or fragment breaks the endpoint, and a
        # password in userinfo would be echoed by connection-error
        # messages (only HA_TOKEN is masked) into logs and tool results.
        valid_url = (
            parsed.scheme in ("http", "https")
            and parsed.hostname
            and parsed.port != 0
            and "@" not in HA_URL
            and "?" not in HA_URL
            and "#" not in HA_URL
        )
    except ValueError:  # .hostname/.port raise on malformed input, quoting part of HA_URL
        valid_url = False
    if not valid_url or any(c.isspace() for c in HA_URL):
        raise ValueError(
            "HA_URL must be an http:// or https:// URL with a hostname and no spaces, "
            "username, password, query, fragment or '@', "
            "e.g. http://homeassistant.local:8123"
        )
    if not HA_TOKEN:
        raise ValueError(
            "HA_TOKEN is not set. Create a long-lived access token in Home Assistant "
            "(Profile > Security) and set HA_TOKEN to it."
        )
    if any(c.isspace() for c in HA_TOKEN):
        raise ValueError(
            "HA_TOKEN contains whitespace; check for a stray space or newline in the pasted token."
        )
    if len(HA_TOKEN) < MIN_TOKEN_LENGTH:
        raise ValueError(
            f"HA_TOKEN is too short ({len(HA_TOKEN)} characters); "
            "paste the full long-lived access token from Home Assistant."
        )


def mask_ha_token(data: Any) -> Any:
    """Keep the server credential out of results even for raw config requests."""
    if not HA_TOKEN:
        return data
    if isinstance(data, str):
        return data.replace(HA_TOKEN, REDACTED)
    if isinstance(data, dict):
        return {mask_ha_token(k): mask_ha_token(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return type(data)(mask_ha_token(v) for v in data)
    return data


def sanitize_for_logging(data: Any) -> Any:
    """Return a copy of data with HA_TOKEN, bearer and Authorization credentials redacted."""
    if isinstance(data, str):
        if HA_TOKEN:
            data = data.replace(HA_TOKEN, REDACTED)
        data = _BEARER.sub(rf"\g<1>{REDACTED}", data)
        return _AUTHORIZATION.sub(rf"\g<1>{REDACTED}", data)
    if isinstance(data, Mapping):
        return {
            mask_ha_token(k): REDACTED if str(k).lower() == "authorization" else sanitize_for_logging(v)
            for k, v in data.items()
        }
    if isinstance(data, (list, tuple)):
        return type(data)(sanitize_for_logging(v) for v in data)
    return data


class RedactingFormatter(logging.Formatter):
    """Log formatter that passes every rendered line through sanitize_for_logging."""

    def format(self, record: logging.LogRecord) -> str:
        return sanitize_for_logging(super().format(record))


def get_ha_headers() -> dict:
    """Return the headers needed for Home Assistant API requests"""
    headers = {
        "Content-Type": "application/json",
    }
    
    # Only add Authorization header if token is provided
    if HA_TOKEN:
        headers["Authorization"] = f"Bearer {HA_TOKEN}"
    
    return headers
