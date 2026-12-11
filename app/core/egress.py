"""Outgoing HTTP guard for hass-mcp.

The server talks to a fixed set of Home Assistant REST endpoints. Tool arguments
(entity IDs, automation IDs, ...) end up inside those URLs, so a crafted argument such as
``x/../../diagnostics/config_entry/<id>`` could otherwise turn a harmless read into a
request to any endpoint, with the server's token.

Two checks run on every request made with the Home Assistant client, in every mode:

1. ``check_raw_url`` looks at the URL as the caller wrote it, before the HTTP library
   normalises it, and refuses anything that can change where the request goes
   (``..``, an embedded query string, percent-encoding, ...).
2. ``check_http_endpoint`` looks at the final URL and refuses any method and path that is
   not one of the endpoints this server is known to use.

Read-only mode (``app.core.readonly``) is checked separately and on top of this.
"""

import re
from urllib.parse import urlsplit

from app import config


class EgressError(Exception):
    """Raised when a request is not one this server is meant to send."""


_ENTITY = r"[a-z0-9_]+\.[a-z0-9_]+"
_ID = r"[A-Za-z0-9_.:+-]+"
_SLUG = r"[a-z0-9_-]+"
_CONFIG_KIND = r"(?:automation|script|scene)"

_ALLOWED: dict[str, tuple[str, ...]] = {
    "GET": (
        r"/api/?",
        r"/api/config",
        r"/api/components",
        r"/api/error_log",
        r"/api/events",
        r"/api/services",
        r"/api/states",
        rf"/api/states/{_ENTITY}",
        r"/api/calendars",
        rf"/api/calendars/{_ENTITY}",
        rf"/api/calendars/{_ENTITY}/events",
        rf"/api/camera_proxy/{_ENTITY}",
        rf"/api/history/period(?:/{_ID})?",
        rf"/api/logbook(?:/{_ID})?",
        rf"/api/config/{_CONFIG_KIND}/config/{_ID}",
        r"/api/config/config_entries/entry",
        rf"/api/config/config_entries/entry/{_ID}",
        rf"/api/hassio/addons/{_SLUG}/logs",
    ),
    "POST": (
        r"/api/template",
        r"/api/config/core/check_config",
        r"/api/services/[a-z0-9_]+/[a-z0-9_]+",
        rf"/api/events/{_ID}",
        rf"/api/webhook/{_ID}",
        rf"/api/calendars/{_ENTITY}/events",
        rf"/api/config/{_CONFIG_KIND}/config/{_ID}",
        rf"/api/config/config_entries/entry/{_ID}/reload",
    ),
    "DELETE": (
        rf"/api/config/{_CONFIG_KIND}/config/{_ID}",
        rf"/api/config/config_entries/entry/{_ID}",
    ),
}

_ALLOWED_RE: dict[str, re.Pattern[str]] = {
    method: re.compile("|".join(f"(?:{p})" for p in patterns))
    for method, patterns in _ALLOWED.items()
}

# Characters that have no place in a URL built by this server. Query parameters are
# always passed separately, never written into the URL.
_FORBIDDEN_IN_PATH = re.compile(r"[?#%\\\s\x00-\x1f]")


def _base() -> tuple[str, str, str]:
    """Return (scheme, netloc, base path) of the configured Home Assistant URL."""
    parts = urlsplit(config.HA_URL)
    return parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/")


def check_raw_url(url: str) -> None:
    """Refuse a URL whose path was tampered with, before it is normalised.

    Args:
        url: The URL exactly as the caller built it.

    Raises:
        EgressError: If the path contains dot segments, a query string, a fragment,
            percent-encoding, a backslash or whitespace.
    """
    tail = url.split("://", 1)[-1]
    raw_path = tail[tail.find("/") :] if "/" in tail else ""
    if _FORBIDDEN_IN_PATH.search(raw_path) or any(
        segment in (".", "..") for segment in raw_path.split("/")
    ):
        raise EgressError(
            "Refused: an identifier contains characters that would change the request "
            "path (such as '..', '?', '#', '%' or a space). Nothing was sent."
        )


def check_http_endpoint(method: str, url: str) -> None:
    """Refuse a request that is not a known Home Assistant endpoint.

    Args:
        method: HTTP method.
        url: The final request URL.

    Raises:
        EgressError: If the host is not the configured Home Assistant, or the method and
            path are not on the allowlist.
    """
    parts = urlsplit(url)
    scheme, netloc, base_path = _base()
    if (parts.scheme.lower(), parts.netloc.lower()) != (scheme, netloc):
        raise EgressError("Refused: request to a host other than the configured HA_URL.")
    path = parts.path
    if base_path:
        if not path.startswith(base_path + "/"):
            raise EgressError("Refused: request outside the configured HA_URL path.")
        path = path[len(base_path) :]
    pattern = _ALLOWED_RE.get(method.upper())
    if pattern is None or not pattern.fullmatch(path):
        raise EgressError(
            f"Refused: {method.upper()} {path} is not an endpoint this server uses. "
            "Nothing was sent."
        )
