"""System API module for hass-mcp.

This module provides functions for interacting with Home Assistant system information.
"""

import logging
import re
from datetime import UTC, datetime
from typing import Any, cast

from app.api.entities import filter_fields
from app.config import HA_URL, get_ha_headers
from app.core import DOMAIN_IMPORTANT_ATTRIBUTES, get_client
from app.core.cache.config import get_cache_config
from app.core.cache.decorator import cached
from app.core.cache.manager import get_cache_manager
from app.core.cache.metrics import get_cache_metrics
from app.core.cache.ttl import TTL_VERY_LONG
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="system")
async def get_hass_version() -> str:
    """
    Get the Home Assistant version from the API.

    Returns:
        Home Assistant version string (e.g., "2025.3.0")

    Example response:
        "2025.3.0"

    Note:
        Returns "unknown" if version cannot be retrieved.
    """
    client = await get_client()
    response = await client.get(f"{HA_URL}/api/config", headers=get_ha_headers())
    response.raise_for_status()
    data = cast(dict[str, Any], response.json())
    return data.get("version", "unknown")


# NOTE: This function is explicitly excluded from caching (US-006)
async def _system_log_text() -> str | None:
    """Render the structured system log as log lines, oldest first; None if unavailable."""
    try:
        entries = await ws_command("system_log/list") or []
    except Exception as e:
        logger.warning(f"System log not available: {e}")
        return None
    lines = []
    for entry in sorted(entries, key=lambda e: e.get("timestamp") or 0):
        stamp = datetime.fromtimestamp(entry.get("timestamp") or 0, UTC).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        logger_name = str(entry.get("name", ""))
        integration = ""
        parts = logger_name.split(".")
        if "components" in parts[:-1]:
            integration = f" [{parts[parts.index('components') + 1]}]"
        message = " | ".join(str(m) for m in entry.get("message") or [])
        count = entry.get("count") or 1
        repeated = f" (x{count})" if count > 1 else ""
        lines.append(
            f"{stamp} {entry.get('level')} ({logger_name}){integration} {message}{repeated}"
        )
    return "\n".join(lines)


# Error logs are highly dynamic and time-sensitive, so they should not be cached
@handle_api_errors
async def get_hass_error_log(
    level: str | None = None,
    integration: str | None = None,
    search_term: str | None = None,
    lines: int | None = None,
) -> dict[str, Any]:
    """
    Get the Home Assistant error log for troubleshooting.

    Args:
        level: Optional filter for log level (e.g., "ERROR", "WARNING").
        integration: Optional filter for integration name (e.g., "mqtt", "hue").
        search_term: Optional text search filter.
        lines: Optional number of most recent lines to include (if less than total).

    Returns:
        A dictionary containing:
        - log_text: The full error log text (filtered if filters applied)
        - error_count: Number of ERROR entries found
        - warning_count: Number of WARNING entries found
        - total_lines: Total number of lines in the returned log
        - integration_mentions: Map of integration names to mention counts
        - filters_applied: Which filters were active (if any)

    Example response:
        {
            "log_text": "...",
            "error_count": 5,
            "warning_count": 10,
            "total_lines": 50,
            "integration_mentions": {
                "hue": 3,
                "mqtt": 2
            },
            "filters_applied": {
                "level": "ERROR"
            }
        }

    Best Practices:
        - Use this tool when troubleshooting specific Home Assistant errors
        - Look for patterns in repeated errors
        - Pay attention to timestamps to correlate errors with events
        - Focus on integrations with many mentions in the log
    """
    try:
        # Call the Home Assistant API error_log endpoint
        url = f"{HA_URL}/api/error_log"
        headers = get_ha_headers()

        client = await get_client()
        response = await client.get(url, headers=headers, timeout=30.0)

        log_text: str | None = response.text if response.status_code == 200 else None
        source = "error_log"
        if response.status_code == 404:
            # Recent Home Assistant versions no longer serve the log file: rebuild the
            # same text from the structured system log.
            log_text = await _system_log_text()
            source = "system_log"

        if log_text is not None:
            # Apply filters (AND semantics)
            filters_applied: dict[str, str | int] = {}
            filtered = True

            if level:
                filters_applied["level"] = level
                log_text = "\n".join(line for line in log_text.split("\n") if level in line.upper())

            if integration:
                filters_applied["integration"] = integration
                log_text = "\n".join(
                    line for line in log_text.split("\n") if integration.lower() in line.lower()
                )

            if search_term:
                filters_applied["search_term"] = search_term
                log_text = "\n".join(
                    line for line in log_text.split("\n") if search_term.lower() in line.lower()
                )

            if lines and lines > 0:
                filters_applied["lines"] = lines
                log_lines = log_text.split("\n")
                log_text = "\n".join(log_lines[-lines:])

            if not filters_applied:
                filtered = False

            total_lines = len(log_text.split("\n")) if log_text.strip() else 0

            # Count errors and warnings
            error_count = log_text.count("ERROR")
            warning_count = log_text.count("WARNING")

            # Extract integration mentions
            integration_mentions = {}

            # Look for patterns like [mqtt], [zwave], etc.
            for match in re.finditer(r"\[([a-zA-Z0-9_]+)\]", log_text):
                integration_name = match.group(1).lower()
                integration_mentions[integration_name] = (
                    integration_mentions.get(integration_name, 0) + 1
                )

            result: dict[str, Any] = {
                "log_text": log_text,
                "error_count": error_count,
                "warning_count": warning_count,
                "total_lines": total_lines,
                "integration_mentions": integration_mentions,
                "source": source,
            }

            if filtered:
                result["filters_applied"] = filters_applied

            return result

        return {
            "error": f"Error retrieving error log: {response.status_code} {response.reason_phrase}",
            "details": response.text,
            "log_text": "",
            "error_count": 0,
            "warning_count": 0,
            "total_lines": 0,
            "integration_mentions": {},
        }
    except Exception as e:
        logger.error(f"Error retrieving Home Assistant error log: {str(e)}")
        return {
            "error": f"Error retrieving error log: {str(e)}",
            "log_text": "",
            "error_count": 0,
            "warning_count": 0,
            "total_lines": 0,
            "integration_mentions": {},
        }


# NOTE: This function is explicitly excluded from caching (US-006)
# System overview includes current entity states which are highly dynamic, so it should not be cached
@handle_api_errors
async def get_system_overview() -> dict[str, Any]:
    """
    Get a comprehensive overview of the entire Home Assistant system.

    Returns:
        A dictionary containing:
        - total_entities: Total count of all entities
        - domains: Dictionary of domains with their entity counts and state distributions
        - domain_samples: Representative sample entities for each domain (2-3 per domain)
        - domain_attributes: Common attributes for each domain
        - area_distribution: Entities grouped by area (if available)
        - domain_count: Number of unique domains
        - most_common_domains: Top 5 domains by entity count

    Example response:
        {
            "total_entities": 150,
            "domains": {
                "light": {"count": 20, "states": {"on": 10, "off": 10}},
                "sensor": {"count": 50, "states": {"unavailable": 2, "30": 48}}
            },
            "domain_samples": {
                "light": [
                    {"entity_id": "light.living_room", "state": "on", "friendly_name": "Living Room"}
                ]
            },
            "domain_attributes": {
                "light": ["brightness", "color_mode", "friendly_name"]
            },
            "area_distribution": {
                "Living Room": {"light": 3, "sensor": 5}
            },
            "domain_count": 10,
            "most_common_domains": [("sensor", 50), ("light", 20)]
        }

    Best Practices:
        - Use this as the first call when exploring an unfamiliar Home Assistant instance
        - Perfect for building context about the structure of the smart home
        - After getting an overview, use domain_summary_tool to dig deeper into specific domains
    """
    try:
        # Get ALL entities with minimal fields for efficiency
        # We retrieve all entities since API calls don't consume tokens, only responses do
        client = await get_client()
        response = await client.get(f"{HA_URL}/api/states", headers=get_ha_headers(), timeout=30.0)
        response.raise_for_status()
        all_entities = cast(list[dict[str, Any]], response.json())

        # Organize by domain
        domains: dict[str, dict[str, Any]] = {}
        domain_samples: dict[str, list[dict[str, Any]]] = {}
        domain_attributes: dict[str, set[str]] = {}
        area_distribution: dict[str, dict[str, int]] = {}

        for entity in all_entities:
            entity_id = entity.get("entity_id", "")
            if "." not in entity_id:
                continue

            domain = entity_id.split(".")[0]
            state = entity.get("state", "unknown")
            attributes = entity.get("attributes", {})
            area_id = attributes.get("area_id")

            # Update domain counts
            if domain not in domains:
                domains[domain] = {"count": 0, "states": {}}
            domains[domain]["count"] += 1
            domains[domain]["states"][state] = domains[domain]["states"].get(state, 0) + 1

            # Collect samples (first 2-3 per domain)
            if domain not in domain_samples:
                domain_samples[domain] = []
            if len(domain_samples[domain]) < 3:
                # Filter to important fields only
                sample = filter_fields(entity, DOMAIN_IMPORTANT_ATTRIBUTES.get(domain, []))
                domain_samples[domain].append(sample)

            # Collect attributes
            if domain not in domain_attributes:
                domain_attributes[domain] = set()
            domain_attributes[domain].update(attributes.keys())

            # Track area distribution
            if area_id:
                if area_id not in area_distribution:
                    area_distribution[area_id] = {}
                area_distribution[area_id][domain] = area_distribution[area_id].get(domain, 0) + 1

        # Convert sets to lists for JSON serialization
        domain_attributes_serializable = {
            domain: list(attrs) for domain, attrs in domain_attributes.items()
        }

        # Calculate most common domains
        most_common_domains = sorted(
            [(domain, data["count"]) for domain, data in domains.items()],
            key=lambda x: x[1],
            reverse=True,
        )[:5]

        return {
            "total_entities": len(all_entities),
            "domains": domains,
            "domain_samples": domain_samples,
            "domain_attributes": domain_attributes_serializable,
            "area_distribution": area_distribution,
            "domain_count": len(domains),
            "most_common_domains": most_common_domains,
        }
    except Exception as e:
        logger.error(f"Error generating system overview: {e}", exc_info=True)
        return {
            "total_entities": 0,
            "domains": {},
            "domain_samples": {},
            "domain_attributes": {},
            "area_distribution": {},
            "domain_count": 0,
            "most_common_domains": [],
            "error": f"Error generating system overview: {str(e)}",
        }


@handle_api_errors
async def get_system_health() -> dict[str, Any]:
    """Get system health information from Home Assistant.

    Returns:
        A dictionary with, per integration that reports health, its information
        (versions, installation type, connectivity checks...). Checks that are still
        running when the answer is sent appear as {"type": "pending"}.
    """
    event = await ws_command("system_health/info", wait_event=True)
    data = (event or {}).get("data", {}) if isinstance(event, dict) else {}
    return {domain: details.get("info", details) for domain, details in data.items()}


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="system")
async def get_core_config() -> dict[str, Any]:
    """
    Get core configuration from Home Assistant.

    Returns:
        A dictionary containing core configuration information including:
        - location_name: The name of the location
        - time_zone: Configured timezone
        - unit_system: Unit system configuration (temperature, length, mass, volume)
        - components: List of all loaded components/integrations
        - version: Home Assistant version
        - latitude/longitude: Location coordinates
        - elevation: Elevation above sea level
        - currency: Configured currency
        - country: Configured country code
        - language: Configured language

        Example response:
        {
            "location_name": "Home",
            "time_zone": "America/New_York",
            "unit_system": {
                "length": "km",
                "mass": "g",
                "temperature": "°C",
                "volume": "L"
            },
            "version": "2025.3.0",
            "components": ["mqtt", "hue", "automation", ...]
        }

    Examples:
        Get timezone, unit system, and location information
        List all loaded components/integrations
        Check Home Assistant version and configuration details

    Best Practices:
        - Use to understand the HA instance configuration
        - Check which components are loaded before using specific integrations
        - Verify timezone and unit system settings for automations
        - Use for debugging location-based automations
    """
    client = await get_client()
    response = await client.get(f"{HA_URL}/api/config", headers=get_ha_headers())
    response.raise_for_status()
    return cast(dict[str, Any], response.json())


@handle_api_errors
async def restart_home_assistant() -> dict[str, Any]:
    """
    Restart Home Assistant.

    Returns:
        Response from the restart operation

    Example response:
        []

    Warning:
        ⚠️ This will restart Home Assistant, causing temporary unavailability.
        All entities and services will be unavailable during restart.
        Use with caution!

    Best Practices:
        - Only restart when necessary (e.g., after configuration changes)
        - Warn users about temporary unavailability
        - Consider restarting during low-activity periods
    """
    client = await get_client()
    response = await client.post(
        f"{HA_URL}/api/services/homeassistant/restart",
        headers=get_ha_headers(),
        json={},
    )
    response.raise_for_status()
    return cast(dict[str, Any], response.json())


@handle_api_errors
async def check_configuration() -> dict[str, Any]:
    """
    Validate Home Assistant configuration without restarting.

    This triggers a check of configuration.yaml and all other configuration files.
    Use this to verify configuration changes before restarting.

    Returns:
        A dictionary containing:
        - result: "valid" or "invalid"
        - errors: Error message if configuration is invalid, null otherwise

    Example response (valid):
        {
            "result": "valid",
            "errors": null
        }

    Example response (invalid):
        {
            "result": "invalid",
            "errors": "Integration not found: missing_integration:"
        }

    Note:
        Requires the 'config' integration to be enabled in Home Assistant.
        This endpoint only checks configuration files, not runtime state.

    Best Practices:
        - Always check configuration before restarting
        - Fix any reported errors before applying changes
        - Use this after editing configuration.yaml or other config files
    """
    client = await get_client()
    response = await client.post(
        f"{HA_URL}/api/config/core/check_config",
        headers=get_ha_headers(),
        json={},
    )
    response.raise_for_status()
    return cast(dict[str, Any], response.json())


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="system")
async def get_components() -> list[str]:
    """
    Get list of currently loaded components/integrations.

    Returns:
        List of component names that are currently loaded in Home Assistant.
        Each component is a string like "sensor.mqtt" or "light.hue".

    Example response:
        [
            "sensor.mqtt",
            "light.hue",
            "automation",
            "script",
            "scene",
            "input_boolean",
            ...
        ]

    Note:
        This returns ALL loaded components, including core components,
        integration platforms, and custom components.
        Use get_core_config() for the same information plus additional config details.

    Best Practices:
        - Use this to check if a specific integration is loaded
        - Verify component availability before using domain-specific features
        - Useful for debugging integration issues
    """
    client = await get_client()
    response = await client.get(f"{HA_URL}/api/components", headers=get_ha_headers())
    response.raise_for_status()
    return cast(list[str], response.json())


@handle_api_errors
async def get_cache_configuration() -> dict[str, Any]:
    """
    Get the current cache configuration.

    Returns:
        A dictionary containing:
        - enabled: Whether caching is enabled
        - backend: The cache backend type (memory, redis, file)
        - default_ttl: Default TTL in seconds
        - max_size: Maximum cache size
        - redis_url: Redis URL if configured (None otherwise)
        - cache_dir: Cache directory path
        - endpoints: Dictionary of endpoint-specific TTL configurations

    Example response:
        {
            "enabled": true,
            "backend": "memory",
            "default_ttl": 300,
            "max_size": 1000,
            "redis_url": None,
            "cache_dir": ".cache",
            "endpoints": {
                "entities": {"ttl": 1800},
                "automations": {"ttl": 3600}
            }
        }

    Best Practices:
        - Use this to check current cache configuration
        - Verify endpoint-specific TTLs are set correctly
        - Check cache backend type before making assumptions about persistence
    """
    config = get_cache_config()
    return config.get_all_config()


@handle_api_errors
async def update_cache_endpoint_ttl(
    domain: str, ttl: int, operation: str | None = None
) -> dict[str, Any]:
    """
    Update the TTL for a specific cache endpoint at runtime.

    Args:
        domain: The API domain (e.g., 'entities', 'automations')
        ttl: TTL in seconds
        operation: Optional operation name (e.g., 'list', 'get_state')

    Returns:
        Dictionary with status and updated configuration

    Example response:
        {
            "status": "success",
            "message": "Updated TTL for entities.list: 1800s",
            "domain": "entities",
            "operation": "list",
            "ttl": 1800
        }

    Best Practices:
        - Use this to adjust TTLs at runtime without restarting
        - Set shorter TTLs for frequently changing data
        - Set longer TTLs for static data
        - Changes take effect immediately for new cache entries
    """
    config = get_cache_config()
    config.update_endpoint_ttl(domain, ttl, operation)
    return {
        "status": "success",
        "message": f"Updated TTL for {domain}{'.' + operation if operation else ''}: {ttl}s",
        "domain": domain,
        "operation": operation,
        "ttl": ttl,
    }


@handle_api_errors
async def reload_cache_config() -> dict[str, Any]:
    """
    Reload cache configuration from file and environment variables.

    Returns:
        Dictionary with status and reloaded configuration

    Example response:
        {
            "status": "success",
            "message": "Cache configuration reloaded",
            "config": {
                "enabled": true,
                "backend": "memory",
                ...
            }
        }

    Best Practices:
        - Use this after modifying the cache configuration file
        - Reload to pick up environment variable changes
        - Note: This resets any runtime TTL changes made via update_cache_endpoint_ttl
    """
    config = get_cache_config()
    config.reload()
    return {
        "status": "success",
        "message": "Cache configuration reloaded",
        "config": config.get_all_config(),
    }


@handle_api_errors
async def get_cache_statistics() -> dict[str, Any]:
    """
    Get comprehensive cache statistics and metrics.

    Returns:
        Dictionary containing:
        - cache_enabled: Whether caching is enabled
        - backend: The cache backend type
        - size: Current cache size (if available)
        - statistics: Overall cache statistics (hits, misses, hit rate, etc.)
        - per_endpoint: Per-endpoint statistics
        - top_endpoints: Top endpoints by various metrics
        - health: Cache health information

    Example response:
        {
            "cache_enabled": true,
            "backend": "memory",
            "size": 1234,
            "statistics": {
                "total_hits": 1523,
                "total_misses": 234,
                "total_sets": 1757,
                "total_deletes": 45,
                "total_invalidations": 12,
                "total_requests": 1757,
                "hit_rate": 0.867,
                "uptime_seconds": 3600.0,
                "performance": {
                    "avg_api_time_ms": 45.2,
                    "avg_cache_time_ms": 0.8,
                    "time_saved_ms": 44.4,
                    "total_api_calls": 234,
                    "total_cache_calls": 1523
                },
                "endpoint_count": 15
            },
            "per_endpoint": {
                "entities:get_entities": {
                    "hits": 450,
                    "misses": 12,
                    "sets": 12,
                    "deletes": 0,
                    "hit_rate": 0.974,
                    "avg_api_time_ms": 50.0,
                    "avg_cache_time_ms": 1.0,
                    "time_saved_ms": 49.0,
                    "api_call_count": 12,
                    "cache_call_count": 462
                }
            },
            "top_endpoints": {
                "by_hits": [
                    ["entities:get_entities", {"hits": 450, ...}]
                ],
                "by_time_saved": [
                    ["entities:get_entities", {"time_saved_ms": 49.0, ...}]
                ]
            },
            "health": {
                "status": "healthy",
                "backend_available": true,
                "size_limit": 1000,
                "size_usage_percent": 12.34
            }
        }

    Best Practices:
        - Use this to monitor cache performance
        - Check hit_rate to evaluate cache effectiveness
        - Review per_endpoint stats to identify optimization opportunities
        - Monitor health to detect issues early
    """
    cache = await get_cache_manager()
    metrics = get_cache_metrics()

    # Get basic statistics
    stats = cache.get_statistics()

    # Get top endpoints by different metrics
    top_by_hits = metrics.get_top_endpoints(limit=10, sort_by="hits")
    top_by_time_saved = metrics.get_top_endpoints(limit=10, sort_by="time_saved_ms")
    top_by_hit_rate = metrics.get_top_endpoints(limit=10, sort_by="hit_rate")

    # Calculate cache health
    health = {
        "status": "healthy",
        "backend_available": cache._enabled and cache._backend is not None,
    }

    # Add size information if available
    if cache._backend and hasattr(cache._backend, "size"):
        current_size = cache._backend.size()
        max_size = cache._config.get_max_size()
        health["size_limit"] = max_size
        health["current_size"] = current_size
        health["size_usage_percent"] = round(
            (current_size / max_size * 100) if max_size > 0 else 0, 2
        )

        # Warn if cache is getting full
        if current_size >= max_size * 0.9:
            health["status"] = "warning"
            health["warning"] = "Cache is nearly full"
        elif current_size >= max_size * 0.95:
            health["status"] = "critical"
            health["warning"] = "Cache is almost full"
    else:
        health["size_limit"] = None
        health["current_size"] = None
        health["size_usage_percent"] = None

    # Check hit rate
    hit_rate = metrics.hit_rate()
    if hit_rate < 0.5:
        health["status"] = "warning" if health["status"] == "healthy" else health["status"]
        if "warning" not in health:
            health["warning"] = "Low cache hit rate"
        else:
            health["warning"] += "; Low cache hit rate"

    return {
        "cache_enabled": stats["enabled"],
        "backend": stats["backend"],
        "size": stats.get("size"),
        "statistics": stats["statistics"],
        "per_endpoint": stats["per_endpoint"],
        "top_endpoints": {
            "by_hits": top_by_hits,
            "by_time_saved": top_by_time_saved,
            "by_hit_rate": top_by_hit_rate,
        },
        "health": health,
    }
