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

MIN_TOKEN_LENGTH = 16
REDACTED = "***"
_BEARER = re.compile(r"(Bearer\s+)[\w\-.~+/]+=*", re.IGNORECASE)


def validate_config() -> None:
    """Fail fast on a malformed HA_URL or HA_TOKEN, before any request is made."""
    parsed = urlparse(HA_URL)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(
            f"HA_URL must be an http:// or https:// URL with a hostname, "
            f"e.g. http://homeassistant.local:8123 (got {HA_URL!r})"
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


def sanitize_for_logging(data: Any) -> Any:
    """Return a copy of data with HA_TOKEN and bearer credentials redacted."""
    if isinstance(data, str):
        if HA_TOKEN:
            data = data.replace(HA_TOKEN, REDACTED)
        return _BEARER.sub(rf"\g<1>{REDACTED}", data)
    if isinstance(data, Mapping):
        return {
            k: REDACTED if str(k).lower() == "authorization" else sanitize_for_logging(v)
            for k, v in data.items()
        }
    if isinstance(data, (list, tuple)):
        return type(data)(sanitize_for_logging(v) for v in data)
    return data


def get_ha_headers() -> dict:
    """Return the headers needed for Home Assistant API requests"""
    headers = {
        "Content-Type": "application/json",
    }
    
    # Only add Authorization header if token is provided
    if HA_TOKEN:
        headers["Authorization"] = f"Bearer {HA_TOKEN}"
    
    return headers
