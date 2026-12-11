"""HTTP client management for hass-mcp.

This module provides a persistent HTTP client for Home Assistant API calls.
"""

import logging
from typing import Any

import httpx

from app.config import get_ssl_verify_value
from app.core.egress import check_http_endpoint, check_raw_url
from app.core.readonly import check_http_request

logger = logging.getLogger(__name__)

# HTTP client instance
_client: httpx.AsyncClient | None = None


def guard_raw_urls(client: httpx.AsyncClient) -> None:
    """Make a client inspect each URL before it is normalised.

    Identifiers supplied by the MCP client are interpolated into URLs. httpx silently
    resolves ``..`` segments, so the check has to happen on the raw string, before the
    request is built.
    """
    build_request = client.build_request

    def guarded(method: str, url: httpx.URL | str, **kwargs: Any) -> httpx.Request:
        check_raw_url(str(url))
        return build_request(method, url, **kwargs)

    client.build_request = guarded  # type: ignore[method-assign]


async def enforce_known_endpoint(request: httpx.Request) -> None:
    """Request hook: only known Home Assistant endpoints may be called.

    Raises:
        EgressError: If the request is not on the endpoint allowlist.
    """
    check_http_endpoint(request.method, str(request.url))


async def enforce_read_only(request: httpx.Request) -> None:
    """Request hook: refuse writes while read-only mode is on.

    Runs before any request leaves the process, so it holds whatever the caller is.

    Raises:
        ReadOnlyError: If read-only mode is on and the request is not a known read.
    """
    check_http_request(request.method, str(request.url))


async def get_client() -> httpx.AsyncClient:
    """
    Get a persistent httpx client for Home Assistant API calls.

    The client is created on first call and reused for subsequent calls.
    This ensures connection pooling and efficient resource usage.

    SSL/TLS verification is configured via the HA_SSL_VERIFY environment variable:
    - "true" (default): Use system CA certificates
    - "false": Disable SSL verification (useful for self-signed certificates)
    - "/path/to/ca.pem": Use custom CA certificate bundle

    Returns:
        An httpx.AsyncClient instance

    Examples:
        client = await get_client()
        response = await client.get(url, headers=headers)
    """
    global _client
    if _client is None:
        ssl_verify = get_ssl_verify_value()
        logger.debug(f"Creating new HTTP client with SSL verify: {ssl_verify}")
        _client = httpx.AsyncClient(
            timeout=10.0,
            verify=ssl_verify,
            event_hooks={"request": [enforce_known_endpoint, enforce_read_only]},
        )
        guard_raw_urls(_client)
    return _client


async def cleanup_client() -> None:
    """
    Close the HTTP client when shutting down.

    This should be called during application shutdown to properly clean up
    the HTTP client and close any open connections.

    Examples:
        await cleanup_client()
    """
    global _client
    if _client:
        logger.debug("Closing HTTP client")
        await _client.aclose()
        _client = None
