"""Blueprints API module for hass-mcp.

This module provides functions for interacting with Home Assistant blueprints.
Blueprints are reusable automation templates.
"""

import logging
import uuid
from typing import Any
from urllib.parse import urlsplit

from app.api.automations import create_automation
from app.core.cache.decorator import cached
from app.core.cache.ttl import TTL_VERY_LONG
from app.core.decorators import handle_api_errors
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)


BLUEPRINT_DOMAINS = ("automation", "script", "template")

# Sources Home Assistant itself can import blueprints from.
IMPORT_HOSTS = (
    "github.com",
    "gist.github.com",
    "raw.githubusercontent.com",
    "gist.githubusercontent.com",
    "community.home-assistant.io",
)


def _check_import_url(url: str) -> str | None:
    """Return an error message unless the URL is an https link to a known source."""
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in IMPORT_HOSTS:
        return f"Blueprints can only be imported over https from: {', '.join(IMPORT_HOSTS)}."
    return None


def _is_safe_path(path: str) -> bool:
    """Return True for a relative path that stays inside the blueprints folder."""
    parts = path.replace("\\", "/").split("/")
    return bool(path) and not path.startswith("/") and ".." not in parts and "" not in parts


def _describe(domain: str, path: str, blueprint: dict[str, Any]) -> dict[str, Any]:
    """Flatten a blueprint/list entry."""
    if "error" in blueprint:
        return {"path": path, "domain": domain, "error": blueprint["error"]}
    metadata = blueprint.get("metadata", {})
    return {
        "path": path,
        "domain": domain,
        "name": metadata.get("name"),
        "description": metadata.get("description"),
        "source_url": metadata.get("source_url"),
        "input": metadata.get("input", {}),
    }


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="blueprints")
async def list_blueprints(domain: str | None = None) -> list[dict[str, Any]]:
    """Get the installed blueprints.

    Args:
        domain: Optional domain to filter by: "automation", "script" or "template".

    Returns:
        List of blueprints with path, domain, name, description, source_url and input.
    """
    domains = [domain] if domain else BLUEPRINT_DOMAINS
    blueprints = []
    for blueprint_domain in domains:
        found = await ws_command("blueprint/list", domain=blueprint_domain) or {}
        blueprints.extend(_describe(blueprint_domain, path, data) for path, data in found.items())
    return blueprints


@handle_api_errors
@cached(ttl=TTL_VERY_LONG, key_prefix="blueprints")
async def get_blueprint(blueprint_id: str, domain: str | None = None) -> dict[str, Any]:
    """Get an installed blueprint and its inputs.

    Args:
        blueprint_id: The blueprint path (e.g. "homeassistant/motion_light.yaml"),
            optionally prefixed with its domain ("automation/homeassistant/motion_light.yaml").
        domain: Optional domain: "automation", "script" or "template".

    Returns:
        The blueprint with path, domain, name, description and input, or an error.
    """
    path = blueprint_id
    if not domain:
        first = blueprint_id.split("/", 1)[0]
        if first in BLUEPRINT_DOMAINS and "/" in blueprint_id:
            domain, path = blueprint_id.split("/", 1)
    candidates = await list_blueprints(domain)
    if candidates and "error" in candidates[0] and "path" not in candidates[0]:
        return candidates[0]
    for blueprint in candidates:
        if blueprint.get("path") in (path, blueprint_id):
            return blueprint
    return {"error": f"Blueprint '{blueprint_id}' not found"}


@handle_api_errors
async def import_blueprint(url: str) -> dict[str, Any]:
    """Import a blueprint from a URL (GitHub, the community forum, a gist) and save it.

    Args:
        url: The blueprint URL.

    Returns:
        The imported blueprint with its path, domain and inputs.
    """
    url_error = _check_import_url(url)
    if url_error:
        return {"error": url_error}
    imported = await ws_command("blueprint/import", url=url)
    blueprint = (imported or {}).get("blueprint", {})
    errors = (imported or {}).get("validation_errors")
    if errors:
        return {"error": f"The blueprint is not valid: {errors}"}
    domain = blueprint.get("metadata", {}).get("domain", "automation")
    path = (imported or {}).get("suggested_filename", "")
    if not path.endswith(".yaml"):
        path = f"{path}.yaml"
    if domain not in BLUEPRINT_DOMAINS or not _is_safe_path(path):
        return {"error": f"Refusing to save blueprint with domain '{domain}' at path '{path}'."}
    if not (imported or {}).get("exists"):
        await ws_command(
            "blueprint/save",
            domain=domain,
            path=path,
            yaml=imported.get("raw_data", ""),
            source_url=url,
        )
    return {
        "status": "already_installed" if imported.get("exists") else "imported",
        **_describe(domain, path, blueprint),
    }


@handle_api_errors
async def create_automation_from_blueprint(
    blueprint_id: str, inputs: dict[str, Any], domain: str | None = None
) -> dict[str, Any]:
    """
    Create automation from blueprint with specified inputs.

    Args:
        blueprint_id: The blueprint ID to use (may include domain and path)
        inputs: Dictionary of input values for the blueprint (must match blueprint input schema)
        domain: Optional domain for the blueprint (e.g., 'automation')

    Returns:
        Response from the automation creation operation

    Example response:
        {
            "automation_id": "automation_12345",
            "status": "created"
        }

    Note:
        This creates a new automation using a blueprint as a template.
        The inputs dictionary must match the blueprint's input schema.
        An automation ID will be automatically generated if not provided in inputs.

    Best Practices:
        - Get blueprint definition first to see required inputs
        - Validate inputs match blueprint schema
        - Use descriptive automation_id in inputs for better organization
    """
    # Get blueprint definition first
    blueprint = await get_blueprint(blueprint_id, domain)

    # Check for errors
    if isinstance(blueprint, dict) and "error" in blueprint:
        return blueprint

    # Construct automation config from blueprint
    # Extract domain from blueprint if not provided
    if not domain:
        domain = blueprint.get("domain", "automation")

    # Construct automation config with blueprint reference
    automation_config: dict[str, Any] = {
        "use_blueprint": {
            "path": blueprint.get("path", blueprint_id),
            "input": inputs,
        }
    }

    # Generate automation_id if not provided in inputs
    automation_id = inputs.get("automation_id")
    if not automation_id:
        automation_id = f"automation_{uuid.uuid4().hex[:8]}"
        automation_config["id"] = automation_id

    # Use the create_automation function
    return await create_automation(automation_config)
