import functools
import logging
import json
import httpx
from typing import List, Dict, Any, Optional, Callable, Awaitable, TypeVar, Union, cast

from app.config import RedactingFormatter, parse_disabled_tools, sanitize_for_logging

# Set up logging
_log_handler = logging.StreamHandler()
_log_handler.setFormatter(RedactingFormatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])
logger = logging.getLogger(__name__)

from app.hass import (
    get_hass_version, get_entity_state, call_service, get_entities,
    get_automations,
    cleanup_client, filter_fields, summarize_domain, get_system_overview,
    get_hass_error_log, get_entity_history, get_entity_history_range,
    get_entity_statistics, get_entity_statistics_range,
    render_template as render_template_api,
)
from app import hass, lovelace

# Type variable for generic functions
T = TypeVar('T')

# Create an MCP server
import os

from mcp.server.fastmcp import FastMCP, Context, Image
from mcp.server.fastmcp.exceptions import ToolError
import mcp.types as types

# When MCP_TRANSPORT is "streamable-http", configure for stateless operation
# so the server works behind load balancers and on hosts like Smithery that
# scale horizontally. Stateful mode is still the right default for local stdio.
_http_mode = os.environ.get("MCP_TRANSPORT") == "streamable-http"

mcp = FastMCP(
    "Hass-MCP",
    # Bind localhost by default. Override with MCP_HOST when running in Docker
    # or behind a reverse proxy. PORT (without prefix) is honored for Smithery
    # and other PaaS conventions.
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("PORT", os.environ.get("MCP_PORT", "8000"))),
    stateless_http=_http_mode,
    json_response=_http_mode,
)


_READ_ONLY_ANNOTATIONS = types.ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_ADDITIVE_WRITE_ANNOTATIONS = types.ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)
_DESTRUCTIVE_ANNOTATIONS = types.ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=False,
)
_DESTRUCTIVE_IDEMPOTENT_ANNOTATIONS = types.ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=True,
    openWorldHint=False,
)
_OPEN_WORLD_DESTRUCTIVE_ANNOTATIONS = types.ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)

def async_handler(command_type: str):
    """
    Simple decorator that logs the command
    
    Args:
        command_type: The type of command (for logging)
    """
    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> T:
            logger.info(f"Executing command: {command_type}")
            return await func(*args, **kwargs)
        return cast(Callable[..., Awaitable[T]], wrapper)
    return decorator

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_version")
async def get_version() -> str:
    """
    Get the Home Assistant version
    
    Returns:
        A string with the Home Assistant version (e.g., "2025.3.0")
    """
    logger.info("Getting Home Assistant version")
    return await get_hass_version()

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_entity")
async def get_entity(entity_id: str, fields: Optional[List[str]] = None, detailed: bool = False) -> dict:
    """
    Get the state of a Home Assistant entity with optional field filtering
    
    Args:
        entity_id: The entity ID to get (e.g. 'light.living_room')
        fields: Optional list of fields to include (e.g. ['state', 'attr.brightness'])
        detailed: If True, returns all entity fields without filtering
                
    Examples:
        entity_id="light.living_room" - basic state check
        entity_id="light.living_room", fields=["state", "attr.brightness"] - specific fields
        entity_id="light.living_room", detailed=True - all details
    """
    logger.info(f"Getting entity state: {entity_id}")
    if detailed:
        # Return all fields
        return await get_entity_state(entity_id, lean=False)
    elif fields:
        # Return only the specified fields
        return await get_entity_state(entity_id, fields=fields)
    else:
        # Return lean format with essential fields
        return await get_entity_state(entity_id, lean=True)

@mcp.tool(annotations=_DESTRUCTIVE_ANNOTATIONS)
@async_handler("entity_action")
async def entity_action(entity_id: str, action: str, params: Optional[Dict[str, Any]] = None) -> dict:
    """
    Perform an action on a Home Assistant entity (on, off, toggle).

    This tool rejects toggle for covers. Use call_service_tool with
    cover.open_cover or cover.close_cover instead.
    
    Args:
        entity_id: The entity ID to control (e.g. 'light.living_room')
        action: The action to perform ('on', 'off', 'toggle')
        params: Optional dictionary of additional parameters for the service call
    
    Returns:
        The response from Home Assistant
    
    Examples:
        entity_id="light.living_room", action="on", params={"brightness": 255}
        entity_id="switch.garden_lights", action="off"
        entity_id="climate.living_room", action="on", params={"temperature": 22.5}
    
    Domain-Specific Parameters:
        - Lights: brightness (0-255), color_temp, rgb_color, transition, effect
        - Climate: temperature, target_temp_high, target_temp_low, hvac_mode
        - Media players: source, volume_level (0-1)
    """
    # Normalize case and whitespace so inputs like "ON" and " Light.Kitchen " are accepted.
    action = action.strip().lower()
    if action not in ["on", "off", "toggle"]:
        return {"error": f"Invalid action: {action}. Valid actions are 'on', 'off', 'toggle'"}

    # Map action to service name
    service = action if action == "toggle" else f"turn_{action}"

    entity_id = entity_id.strip().lower()
    # Extract the domain from the entity_id
    domain = entity_id.split(".")[0]
    if domain == "cover" and action == "toggle":
        return {
            "error": "Cannot toggle a cover. Use call_service_tool with cover.open_cover or cover.close_cover."
        }

    # Prepare service data. The explicit entity_id wins: a params entry
    # must not silently retarget the action at a different entity.
    data = {**(params or {}), "entity_id": entity_id}
    
    logger.info(f"Performing action '{action}' on entity: {entity_id} with params: {params}")
    return await call_service(domain, service, data)

@mcp.resource("hass://entities/{entity_id}")
@async_handler("get_entity_resource")
async def get_entity_resource(entity_id: str) -> str:
    """
    Get the state of a Home Assistant entity as a resource
    
    This endpoint provides a standard view with common entity information.
    For comprehensive attribute details, use the /detailed endpoint.
    
    Args:
        entity_id: The entity ID to get information for
    """
    logger.info(f"Getting entity resource: {entity_id}")
    
    state = await get_entity_state(entity_id, lean=True)
    
    # Check if there was an error
    if "error" in state:
        return f"# Entity: {entity_id}\n\nError retrieving entity: {state['error']}"
    
    # Format the entity as markdown
    result = f"# Entity: {entity_id}\n\n"
    
    # Get friendly name if available
    friendly_name = state.get("attributes", {}).get("friendly_name")
    if friendly_name and friendly_name != entity_id:
        result += f"**Name**: {friendly_name}\n\n"
    
    # Add state
    result += f"**State**: {state.get('state')}\n\n"
    
    # Add domain info
    domain = entity_id.split(".")[0]
    result += f"**Domain**: {domain}\n\n"
    
    # Add key attributes based on domain type
    attributes = state.get("attributes", {})
    
    # Add a curated list of important attributes
    important_attrs = []
    
    # Common attributes across many domains
    common_attrs = ["device_class", "unit_of_measurement", "friendly_name"]
    
    # Domain-specific important attributes
    if domain == "light":
        important_attrs = ["brightness", "color_temp", "rgb_color", "supported_features", "supported_color_modes"] 
    elif domain == "sensor":
        important_attrs = ["unit_of_measurement", "device_class", "state_class"]
    elif domain == "climate":
        important_attrs = ["hvac_mode", "hvac_action", "temperature", "current_temperature", "target_temp_*"]
    elif domain == "media_player":
        important_attrs = ["media_title", "media_artist", "source", "volume_level", "media_content_type"]
    elif domain == "switch" or domain == "binary_sensor":
        important_attrs = ["device_class", "is_on"]
    
    # Combine with common attributes
    important_attrs.extend(common_attrs)
    
    # Deduplicate the list while preserving order
    important_attrs = list(dict.fromkeys(important_attrs))
    
    # Create and add the important attributes section
    result += "## Key Attributes\n\n"
    
    # Display only the important attributes that exist
    displayed_attrs = 0
    for attr_name in important_attrs:
        # Handle wildcard attributes (e.g., target_temp_*)
        if attr_name.endswith("*"):
            prefix = attr_name[:-1]
            matching_attrs = [name for name in attributes if name.startswith(prefix)]
            for name in matching_attrs:
                result += f"- **{name}**: {attributes[name]}\n"
                displayed_attrs += 1
        # Regular attribute match
        elif attr_name in attributes:
            attr_value = attributes[attr_name]
            if isinstance(attr_value, (list, dict)) and len(str(attr_value)) > 100:
                result += f"- **{attr_name}**: *[Complex data]*\n"
            else:
                result += f"- **{attr_name}**: {attr_value}\n"
            displayed_attrs += 1
    
    # If no important attributes were found, show a message
    if displayed_attrs == 0:
        result += "No key attributes found for this entity type.\n\n"
    
    # Add attribute count and link to detailed view
    total_attr_count = len(attributes)
    if total_attr_count > displayed_attrs:
        hidden_count = total_attr_count - displayed_attrs
        result += f"\n**Note**: Showing {displayed_attrs} of {total_attr_count} total attributes. "
        result += f"{hidden_count} additional attributes are available in the [detailed view](/api/resource/hass://entities/{entity_id}/detailed).\n\n"
    
    # Add last updated time if available
    if "last_updated" in state:
        result += f"**Last Updated**: {state['last_updated']}\n"
    
    return result

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("list_entities")
async def list_entities(
    domain: Optional[str] = None, 
    search_query: Optional[str] = None, 
    limit: int = 100,
    fields: Optional[List[str]] = None,
    detailed: bool = False
) -> List[Dict[str, Any]]:
    """
    Get a list of Home Assistant entities with optional filtering
    
    Args:
        domain: Optional domain to filter by (e.g., 'light', 'switch', 'sensor')
        search_query: Optional search term to filter entities by name, id, or attributes
                     (Note: Does not support wildcards. To get all entities, leave this empty)
        limit: Maximum number of entities to return (default: 100)
        fields: Optional list of specific fields to include in each entity
        detailed: If True, returns all entity fields without filtering
    
    Returns:
        A list of entity dictionaries with lean formatting by default
    
    Examples:
        domain="light" - get all lights
        search_query="kitchen", limit=20 - search entities
        domain="sensor", detailed=True - full sensor details
    
    Best Practices:
        - Use lean format (default) for most operations
        - Prefer domain filtering over no filtering
        - For domain overviews, use domain_summary_tool instead of list_entities
        - Only request detailed=True when necessary for full attribute inspection
        - To get all entity types/domains, use list_entities without a domain filter, 
          then extract domains from entity_ids
    """
    try:
        _validate_limit(limit)
    except ValueError as e:
        raise ToolError(str(e)) from e
    log_message = "Getting entities"
    if domain:
        log_message += f" for domain: {domain}"
    if search_query:
        log_message += f" matching: '{search_query}'"
    if limit != 100:
        log_message += f" (limit: {limit})"
    if detailed:
        log_message += " (detailed format)"
    elif fields:
        log_message += f" (custom fields: {fields})"
    else:
        log_message += " (lean format)"
    
    logger.info(log_message)
    
    # Handle special case where search_query is a wildcard/asterisk - just ignore it
    if search_query == "*":
        search_query = None
        logger.info("Converting '*' search query to None (retrieving all entities)")
    
    # Use the updated get_entities function with field filtering
    entities = await get_entities(
        domain=domain, 
        search_query=search_query, 
        limit=limit,
        fields=fields,
        lean=not detailed  # Use lean format unless detailed is requested
    )
    if isinstance(entities, dict) and "error" in entities:
        raise ToolError(entities["error"])
    return entities

@mcp.resource("hass://entities")
@async_handler("get_all_entities_resource")
async def get_all_entities_resource() -> str:
    """
    Get a list of all Home Assistant entities as a resource
    
    This endpoint returns a complete list of all entities in Home Assistant, 
    organized by domain. For token efficiency with large installations,
    consider using domain-specific endpoints or the domain summary instead.
    
    Returns:
        A markdown formatted string listing all entities grouped by domain
        
    Examples:
        ```
        # Get all entities
        entities = mcp.get_resource("hass://entities")
        ```
        
    Best Practices:
        - WARNING: This endpoint can return large amounts of data with many entities
        - Prefer domain-filtered endpoints: hass://entities/domain/{domain}
        - For overview information, use domain summaries instead of full entity lists
        - Consider starting with a search if looking for specific entities
    """
    logger.info("Getting all entities as a resource")
    entities = await get_entities(lean=True, limit=0)
    
    # Check if there was an error
    if isinstance(entities, dict) and "error" in entities:
        return f"Error retrieving entities: {entities['error']}"
    if len(entities) == 1 and isinstance(entities[0], dict) and "error" in entities[0]:
        return f"Error retrieving entities: {entities[0]['error']}"
    
    # Format the entities as a string
    result = "# Home Assistant Entities\n\n"
    result += f"Total entities: {len(entities)}\n\n"
    result += "⚠️ **Note**: For better performance and token efficiency, consider using:\n"
    result += "- Domain filtering: `hass://entities/domain/{domain}`\n"
    result += "- Domain summaries: `hass://entities/domain/{domain}/summary`\n"
    result += "- Entity search: `hass://search/{query}`\n\n"
    
    # Group entities by domain for better organization
    domains = {}
    for entity in entities:
        domain = entity["entity_id"].split(".")[0]
        if domain not in domains:
            domains[domain] = []
        domains[domain].append(entity)
    
    # Build the string with entities grouped by domain
    for domain in sorted(domains.keys()):
        domain_count = len(domains[domain])
        result += f"## {domain.capitalize()} ({domain_count})\n\n"
        for entity in sorted(domains[domain], key=lambda e: e["entity_id"]):
            # Get a friendly name if available
            friendly_name = entity.get("attributes", {}).get("friendly_name", "")
            result += f"- **{entity['entity_id']}**: {entity['state']}"
            if friendly_name and friendly_name != entity["entity_id"]:
                result += f" ({friendly_name})"
            result += "\n"
        result += "\n"
    
    return result

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_entities_by_area")
async def get_entities_by_area(
    area: str,
    domain: Optional[str] = None,
    lean: bool = True,
) -> Dict[str, Any]:
    """
    Get all entities assigned to a specific Home Assistant area (room).

    Area lookup is case-insensitive and matches the area's name as configured
    in Home Assistant (e.g., "Kitchen", "Living Room"). Entities inherit their
    area from their parent device when no area is set directly, matching HA's
    own resolution behavior.

    Args:
        area: Name of the area to filter by (case-insensitive)
        domain: Optional domain to further filter results (e.g., 'light')
        lean: If True (default), returns token-efficient entity records

    Returns:
        A dictionary containing:
        - area: The matched area name (as canonicalized by HA)
        - count: Number of matching entities
        - entities: List of entity records with their state and area

    Examples:
        get_entities_by_area(area="Kitchen") - everything in the kitchen
        get_entities_by_area(area="Living Room", domain="light") - lights only
    """
    logger.info(f"Listing entities in area: {area} (domain={domain})")
    entities = await get_entities(domain=domain, limit=10_000, lean=lean)
    if isinstance(entities, dict) and "error" in entities:
        return {"error": entities["error"], "area": area, "count": 0, "entities": []}

    needle = area.strip().lower()
    matches = [
        e for e in entities
        if (e.get("area") or "").lower() == needle
    ]
    canonical_area = matches[0]["area"] if matches else area
    return {
        "area": canonical_area,
        "count": len(matches),
        "entities": matches,
    }


# An entity_id or friendly_name seldom contains the kind of device, such as
# "lamp" in "kitchen lamp". A search with that word then finds no entity.
# This map gives the domain that each kind word usually means.
KIND_WORDS = {
    "light": "light", "lights": "light", "lamp": "light", "lamps": "light",
    "switch": "switch", "switches": "switch",
    "fan": "fan", "fans": "fan",
    "lock": "lock", "locks": "lock",
    "cover": "cover", "blind": "cover", "blinds": "cover",
    "shade": "cover", "shades": "cover",
    "thermostat": "climate",
    "camera": "camera", "cameras": "camera",
    "vacuum": "vacuum",
    "scene": "scene", "script": "script", "automation": "automation",
}


def split_kind_word(query: str) -> Optional[tuple[str, str]]:
    """Return the rest of the query and a domain when the last word is a kind word."""
    words = query.lower().split()
    if len(words) < 2 or words[-1] not in KIND_WORDS:
        return None
    return " ".join(words[:-1]), KIND_WORDS[words[-1]]


async def search_entities(query: str, limit: int) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
    """Search entities. If none match, search again without the last kind word, in its domain."""
    entities = await get_entities(search_query=query, limit=limit, lean=True)
    kind = split_kind_word(query)
    if entities or not kind:
        return entities
    rest, domain = kind
    logger.info(f"No match for '{query}'; retrying '{rest}' in domain '{domain}'")
    return await get_entities(domain=domain, search_query=rest, limit=limit, lean=True)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("search_entities_tool")
async def search_entities_tool(query: str, limit: int = 20) -> Dict[str, Any]:
    """
    Search for entities matching a query string
    
    Args:
        query: The search query to match against entity IDs, names, and attributes.
              (Note: Does not support wildcards. To get all entities, leave this blank or use list_entities tool)
              If no entity matches and the last word is a kind of device ("porch light",
              "desk lamp"), the tool searches again without that word, in that domain.
        limit: Maximum number of results to return (default: 20)
    
    Returns:
        A dictionary containing search results and metadata:
        - count: Total number of matching entities found
        - results: List of matching entities with essential information
        - domains: Map of domains with counts (e.g. {"light": 3, "sensor": 2})
        
    Examples:
        query="temperature" - find temperature entities
        query="living room", limit=10 - find living room entities
        query="", limit=500 - list all entity types
        
    """
    try:
        _validate_limit(limit)
    except ValueError as e:
        return {"error": str(e), "count": 0, "results": [], "domains": {}}
    logger.info(f"Searching for entities matching: '{query}' with limit: {limit}")
    
    # Special case - treat "*" as empty query to just return entities without filtering
    if query == "*":
        query = ""
        logger.info("Converting '*' to empty query (retrieving all entities up to limit)")
    
    # Handle empty query as a special case to just return entities up to the limit
    if not query or not query.strip():
        logger.info(f"Empty query - retrieving up to {limit} entities without filtering")
        entities = await get_entities(limit=limit, lean=True)
        
        # Check if there was an error
        if isinstance(entities, dict) and "error" in entities:
            return {"error": entities["error"], "count": 0, "results": [], "domains": {}}
        
        # No query, but we'll return a structured result anyway
        domains_count = {}
        simplified_entities = []
        
        for entity in entities:
            domain = entity["entity_id"].split(".")[0]
            
            # Count domains
            if domain not in domains_count:
                domains_count[domain] = 0
            domains_count[domain] += 1
            
            # Create simplified entity representation
            simplified_entity = {
                "entity_id": entity["entity_id"],
                "state": entity["state"],
                "domain": domain,
                "friendly_name": entity.get("attributes", {}).get("friendly_name", entity["entity_id"])
            }
            
            # Add key attributes based on domain
            attributes = entity.get("attributes", {})
            
            # Include domain-specific important attributes
            if domain == "light" and "brightness" in attributes:
                simplified_entity["brightness"] = attributes["brightness"]
            elif domain == "sensor" and "unit_of_measurement" in attributes:
                simplified_entity["unit"] = attributes["unit_of_measurement"]
            elif domain == "climate" and "temperature" in attributes:
                simplified_entity["temperature"] = attributes["temperature"]
            elif domain == "media_player" and "media_title" in attributes:
                simplified_entity["media_title"] = attributes["media_title"]
            
            simplified_entities.append(simplified_entity)
        
        # Return structured response for empty query
        return {
            "count": len(simplified_entities),
            "results": simplified_entities,
            "domains": domains_count,
            "query": "all entities (no filtering)"
        }
    
    # Normal search with non-empty query
    entities = await search_entities(query, limit)
    
    # Check if there was an error
    if isinstance(entities, dict) and "error" in entities:
        return {"error": entities["error"], "count": 0, "results": [], "domains": {}}
    
    # Prepare the results
    domains_count = {}
    simplified_entities = []
    
    for entity in entities:
        domain = entity["entity_id"].split(".")[0]
        
        # Count domains
        if domain not in domains_count:
            domains_count[domain] = 0
        domains_count[domain] += 1
        
        # Create simplified entity representation
        simplified_entity = {
            "entity_id": entity["entity_id"],
            "state": entity["state"],
            "domain": domain,
            "friendly_name": entity.get("attributes", {}).get("friendly_name", entity["entity_id"])
        }
        
        # Add key attributes based on domain
        attributes = entity.get("attributes", {})
        
        # Include domain-specific important attributes
        if domain == "light" and "brightness" in attributes:
            simplified_entity["brightness"] = attributes["brightness"]
        elif domain == "sensor" and "unit_of_measurement" in attributes:
            simplified_entity["unit"] = attributes["unit_of_measurement"]
        elif domain == "climate" and "temperature" in attributes:
            simplified_entity["temperature"] = attributes["temperature"]
        elif domain == "media_player" and "media_title" in attributes:
            simplified_entity["media_title"] = attributes["media_title"]
        
        simplified_entities.append(simplified_entity)
    
    # Return structured response
    return {
        "count": len(simplified_entities),
        "results": simplified_entities,
        "domains": domains_count,
        "query": query
    }
    
@mcp.resource("hass://search/{query}/{limit}")
@async_handler("search_entities_resource_with_limit")
async def search_entities_resource_with_limit(query: str, limit: str) -> str:
    """
    Search for entities matching a query string with a specified result limit
    
    This endpoint extends the basic search functionality by allowing you to specify
    a custom limit on the number of results returned. It's useful for both broader
    searches (larger limit) and more focused searches (smaller limit).
    
    Args:
        query: The search query to match against entity IDs, names, and attributes
        limit: Maximum number of entities to return (as a string, will be converted to int)
    
    Returns:
        A markdown formatted string with search results and a JSON summary
        
    Examples:
        ```
        # Search with a larger limit (up to 50 results)
        results = mcp.get_resource("hass://search/sensor/50")
        
        # Search with a smaller limit for focused results
        results = mcp.get_resource("hass://search/kitchen/5")
        ```
        
    Best Practices:
        - Use smaller limits (5-10) for focused searches where you need just a few matches
        - Use larger limits (30-50) for broader searches when you need more comprehensive results
        - Balance larger limits against token usage - more results means more tokens
        - Consider domain-specific searches for better precision: "light kitchen" instead of just "kitchen"
    """
    try:
        limit_int = int(limit)
        if limit_int <= 0:
            limit_int = 20
    except ValueError:
        limit_int = 20
        
    logger.info(f"Searching for entities matching: '{query}' with custom limit: {limit_int}")
    
    if not query or not query.strip():
        return "# Entity Search\n\nError: No search query provided"
    
    entities = await search_entities(query, limit_int)
    
    # Check if there was an error
    if isinstance(entities, dict) and "error" in entities:
        return f"# Entity Search\n\nError retrieving entities: {entities['error']}"
    
    # Format the search results
    result = f"# Entity Search Results for '{query}' (Limit: {limit_int})\n\n"
    
    if not entities:
        result += "No entities found matching your search query.\n"
        return result
    
    result += f"Found {len(entities)} matching entities:\n\n"
    
    # Group entities by domain for better organization
    domains = {}
    for entity in entities:
        domain = entity["entity_id"].split(".")[0]
        if domain not in domains:
            domains[domain] = []
        domains[domain].append(entity)
    
    # Build the string with entities grouped by domain
    for domain in sorted(domains.keys()):
        result += f"## {domain.capitalize()}\n\n"
        for entity in sorted(domains[domain], key=lambda e: e["entity_id"]):
            # Get a friendly name if available
            friendly_name = entity.get("attributes", {}).get("friendly_name", entity["entity_id"])
            result += f"- **{entity['entity_id']}**: {entity['state']}"
            if friendly_name != entity["entity_id"]:
                result += f" ({friendly_name})"
            result += "\n"
        result += "\n"
    
    # Add a more structured summary section for easy LLM processing
    result += "## Summary in JSON format\n\n"
    result += "```json\n"
    
    # Create a simplified JSON representation with only essential fields
    simplified_entities = []
    for entity in entities:
        simplified_entity = {
            "entity_id": entity["entity_id"],
            "state": entity["state"],
            "domain": entity["entity_id"].split(".")[0],
            "friendly_name": entity.get("attributes", {}).get("friendly_name", entity["entity_id"])
        }
        
        # Add key attributes based on domain type if they exist
        domain = entity["entity_id"].split(".")[0]
        attributes = entity.get("attributes", {})
        
        # Include domain-specific important attributes
        if domain == "light" and "brightness" in attributes:
            simplified_entity["brightness"] = attributes["brightness"]
        elif domain == "sensor" and "unit_of_measurement" in attributes:
            simplified_entity["unit"] = attributes["unit_of_measurement"]
        elif domain == "climate" and "temperature" in attributes:
            simplified_entity["temperature"] = attributes["temperature"]
        elif domain == "media_player" and "media_title" in attributes:
            simplified_entity["media_title"] = attributes["media_title"]
        
        simplified_entities.append(simplified_entity)
    
    result += json.dumps(simplified_entities, indent=2)
    result += "\n```\n"
    
    return result

# The domain_summary_tool is already implemented, no need to duplicate it

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("domain_summary")
async def domain_summary_tool(domain: str, example_limit: int = 3) -> Dict[str, Any]:
    """
    Get a summary of entities in a specific domain
    
    Args:
        domain: The domain to summarize (e.g., 'light', 'switch', 'sensor')
        example_limit: Maximum number of examples to include for each state
    
    Returns:
        A dictionary containing:
        - total_count: Number of entities in the domain
        - state_distribution: Count of entities in each state
        - examples: Sample entities for each state
        - common_attributes: Most frequently occurring attributes
        
    Examples:
        domain="light" - get light summary
        domain="climate", example_limit=5 - climate summary with more examples
    Best Practices:
        - Use this before retrieving all entities in a domain to understand what's available    """
    logger.info(f"Getting domain summary for: {domain}")
    return await summarize_domain(domain, example_limit)

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("system_overview")
async def system_overview() -> Dict[str, Any]:
    """
    Get a comprehensive overview of the entire Home Assistant system
    
    Returns:
        A dictionary containing:
        - total_entities: Total count of all entities
        - domains: Dictionary of domains with their entity counts and state distributions
        - domain_samples: Representative sample entities for each domain (2-3 per domain)
        - domain_attributes: Common attributes for each domain
        - area_distribution: Entities grouped by area (if available)
        
    Examples:
        Returns domain counts, sample entities, and common attributes
    Best Practices:
        - Use this as the first call when exploring an unfamiliar Home Assistant instance
        - Perfect for building context about the structure of the smart home
        - After getting an overview, use domain_summary_tool to dig deeper into specific domains
    """
    logger.info("Generating complete system overview")
    return await get_system_overview()

@mcp.resource("hass://entities/{entity_id}/detailed")
@async_handler("get_entity_resource_detailed")
async def get_entity_resource_detailed(entity_id: str) -> str:
    """
    Get detailed information about a Home Assistant entity as a resource
    
    Use this detailed view selectively when you need to:
    - Understand all available attributes of an entity
    - Debug entity behavior or capabilities
    - See comprehensive state information
    
    For routine operations where you only need basic state information,
    prefer the standard entity endpoint or specify fields in the get_entity tool.
    
    Args:
        entity_id: The entity ID to get information for
    """
    logger.info(f"Getting detailed entity resource: {entity_id}")
    
    # Get all fields, no filtering (detailed view explicitly requests all data)
    state = await get_entity_state(entity_id, lean=False)
    
    # Check if there was an error
    if "error" in state:
        return f"# Entity: {entity_id}\n\nError retrieving entity: {state['error']}"
    
    # Format the entity as markdown
    result = f"# Entity: {entity_id} (Detailed View)\n\n"
    
    # Get friendly name if available
    friendly_name = state.get("attributes", {}).get("friendly_name")
    if friendly_name and friendly_name != entity_id:
        result += f"**Name**: {friendly_name}\n\n"
    
    # Add state
    result += f"**State**: {state.get('state')}\n\n"
    
    # Add domain and entity type information
    domain = entity_id.split(".")[0]
    result += f"**Domain**: {domain}\n\n"
    
    # Add usage guidance
    result += "## Usage Note\n"
    result += "This is the detailed view showing all entity attributes. For token-efficient interactions, "
    result += "consider using the standard entity endpoint or the get_entity tool with field filtering.\n\n"
    
    # Add all attributes with full details
    attributes = state.get("attributes", {})
    if attributes:
        result += "## Attributes\n\n"
        
        # Sort attributes for better organization
        sorted_attrs = sorted(attributes.items())
        
        # Format each attribute with complete information
        for attr_name, attr_value in sorted_attrs:
            # Format the attribute value
            if isinstance(attr_value, (list, dict)):
                attr_str = json.dumps(attr_value, indent=2)
                result += f"- **{attr_name}**:\n```json\n{attr_str}\n```\n"
            else:
                result += f"- **{attr_name}**: {attr_value}\n"
    
    # Add context data section
    result += "\n## Context Data\n\n"
    
    # Add last updated time if available
    if "last_updated" in state:
        result += f"**Last Updated**: {state['last_updated']}\n"
    
    # Add last changed time if available
    if "last_changed" in state:
        result += f"**Last Changed**: {state['last_changed']}\n"
    
    # Add entity ID and context information
    if "context" in state:
        context = state["context"]
        result += f"**Context ID**: {context.get('id', 'N/A')}\n"
        if "parent_id" in context:
            result += f"**Parent Context**: {context['parent_id']}\n"
        if "user_id" in context:
            result += f"**User ID**: {context['user_id']}\n"
    
    # Add related entities suggestions
    related_domains = []
    if domain == "light":
        related_domains = ["switch", "scene", "automation"]
    elif domain == "sensor":
        related_domains = ["binary_sensor", "input_number", "utility_meter"]
    elif domain == "climate":
        related_domains = ["sensor", "switch", "fan"]
    elif domain == "media_player":
        related_domains = ["remote", "switch", "sensor"]
    
    if related_domains:
        result += "\n## Related Entity Types\n\n"
        result += "You may want to check entities in these related domains:\n"
        for related in related_domains:
            result += f"- {related}\n"
    
    return result

@mcp.resource("hass://entities/domain/{domain}")
@async_handler("list_states_by_domain_resource")
async def list_states_by_domain_resource(domain: str) -> str:
    """
    Get a list of entities for a specific domain as a resource
    
    This endpoint provides all entities of a specific type (domain). It's much more
    token-efficient than retrieving all entities when you only need entities of a 
    specific type.
    
    Args:
        domain: The domain to filter by (e.g., 'light', 'switch', 'sensor')
    
    Returns:
        A markdown formatted string with all entities in the specified domain
        
    Examples:
        ```
        # Get all lights
        lights = mcp.get_resource("hass://entities/domain/light")
        
        # Get all climate devices
        climate = mcp.get_resource("hass://entities/domain/climate")
        
        # Get all sensors
        sensors = mcp.get_resource("hass://entities/domain/sensor")
        ```
        
    Best Practices:
        - Use this endpoint when you need detailed information about all entities of a specific type
        - For a more concise overview, use the domain summary endpoint: hass://entities/domain/{domain}/summary
        - For sensors and other high-count domains, consider using a search to further filter results
    """
    logger.info(f"Getting entities for domain: {domain}")
    
    # Fixed pagination values for now
    page = 1
    page_size = 50
    
    # Get all entities for the specified domain (using lean format for token efficiency)
    entities = await get_entities(domain=domain, lean=True, limit=0)
    
    # Check if there was an error
    if isinstance(entities, dict) and "error" in entities:
        return f"Error retrieving entities: {entities['error']}"
    
    # Format the entities as a string
    result = f"# {domain.capitalize()} Entities\n\n"
    
    # Pagination info (fixed for now due to MCP limitations)
    total_entities = len(entities)
    
    # List the entities
    for entity in sorted(entities, key=lambda e: e["entity_id"]):
        # Get a friendly name if available
        friendly_name = entity.get("attributes", {}).get("friendly_name", entity["entity_id"])
        result += f"- **{entity['entity_id']}**: {entity['state']}"
        if friendly_name != entity["entity_id"]:
            result += f" ({friendly_name})"
        result += "\n"
    
    # Add link to summary
    result += f"\n## Related Resources\n\n"
    result += f"- [View domain summary](/api/resource/hass://entities/domain/{domain}/summary)\n"
    
    return result

# Automation management MCP tools
@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("list_automations")
async def list_automations() -> List[Dict[str, Any]]:
    """
    Get a list of all automations from Home Assistant
    
    This function retrieves all automations configured in Home Assistant,
    including their IDs, entity IDs, state, and display names.
    
    Returns:
        A list of automation dictionaries, each containing id, entity_id, 
        state, and alias (friendly name) fields.
        
    Examples:
        Returns all automation objects with state and friendly names
    
    """
    logger.info("Getting all automations")
    try:
        automations = await get_automations()
    except Exception as exc:
        raise ToolError(sanitize_for_logging(str(exc))) from None

    match automations:
        case {"error": message} | [{"error": message}]:
            raise ToolError(message)
    return automations


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_automation_config")
async def get_automation_config(
    entity_id: str, redact_sensitive: bool = True
) -> dict[str, Any]:
    """Get one automation's configuration (triggers, conditions, actions) as JSON.

    Read-only. Requires a Home Assistant admin token: the config is read
    from the UI editor endpoint using the automation's configured ID
    (attributes.id). Automations without a configured ID, or whose config
    the editor cannot retrieve, return a clear error.

    Sensitive values (passwords, tokens, authorization headers, webhook
    IDs, alarm codes, credentials embedded in URLs) are redacted by
    default, keeping the config structure and non-sensitive values. Set
    redact_sensitive=False only when the raw values are explicitly needed.

    Examples:
        get_automation_config("automation.motion_lighting")
    """
    return await hass.get_automation_config(
        entity_id, redact_sensitive=redact_sensitive
    )


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_script_config")
async def get_script_config(
    entity_id: str, redact_sensitive: bool = True
) -> dict[str, Any]:
    """Get one script's configuration (sequence, fields, mode) as JSON.

    Read-only. Requires a Home Assistant admin token: the config is read
    from the UI editor endpoint using the script's configured key, which
    is resolved through the entity registry so a renamed entity ID still
    finds its script. Scripts whose config the editor cannot retrieve
    return a clear error.

    Sensitive values (passwords, tokens, authorization headers, webhook
    IDs, alarm codes, credentials embedded in URLs) are redacted by
    default, keeping the config structure and non-sensitive values. Set
    redact_sensitive=False only when the raw values are explicitly needed.

    Examples:
        get_script_config("script.turn_off_lights")
    """
    return await hass.get_script_config(
        entity_id, redact_sensitive=redact_sensitive
    )


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("list_automation_traces")
async def list_automation_traces(
    automation_id: str, limit: int = 10, redact_sensitive: bool = True
) -> dict[str, Any]:
    """List recent automation runs, newest first. Requires Home Assistant admin access.

    Use the automation's configured ID (attributes.id from get_entity with
    detailed=True). A positive limit caps the number of runs. Each summary
    includes the run ID, timestamps, state, script execution status and any error.
    Sensitive values in error text are redacted by default, as in
    get_automation_config; set redact_sensitive=False only when the raw
    values are explicitly needed.

    Examples:
        list_automation_traces("1700000000000", limit=3)
    """
    try:
        _validate_limit(limit)
    except ValueError as e:
        return {"automation_id": automation_id, "error": sanitize_for_logging(str(e)), "traces": []}
    runs = await hass.get_automation_traces(
        automation_id, redact_sensitive=redact_sensitive
    )
    return {"automation_id": automation_id, "traces": runs[:limit]}


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_automation_trace")
async def get_automation_trace(
    automation_id: str, run_id: str, redact_sensitive: bool = True
) -> dict[str, Any]:
    """Inspect a run's trigger, condition and action steps, timing, state and errors.

    Use the configured automation ID and a run_id from list_automation_traces.
    Requires Home Assistant admin access. A trace embeds the automation's
    config and the variables and service data each step ran with, so
    sensitive values are redacted by default, as in get_automation_config;
    set redact_sensitive=False only when the raw values are explicitly needed.

    Examples:
        get_automation_trace("1700000000000", "031ac10af84c43879d39ef3277c1856c")
    """
    return await hass.get_automation_trace(
        automation_id, run_id, redact_sensitive=redact_sensitive
    )


@mcp.tool(annotations=_DESTRUCTIVE_ANNOTATIONS)
@async_handler("restart_ha")
async def restart_ha() -> Dict[str, Any]:
    """
    Restart Home Assistant
    
    ⚠️ WARNING: Temporarily disrupts all Home Assistant operations
    
    Returns:
        Result of restart operation
    """
    logger.info("Restarting Home Assistant")
    return await call_service_tool("homeassistant", "restart")

@mcp.tool(annotations=_OPEN_WORLD_DESTRUCTIVE_ANNOTATIONS)
@async_handler("call_service")
async def call_service_tool(domain: str, service: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Call any Home Assistant service (low-level API access).

    One exception: cover.toggle is refused, and so is homeassistant.toggle
    when entity_id names a cover. Use cover.open_cover or
    cover.close_cover instead. Put entity_id at the top level of data;
    target is not supported for this call. Covers reached through a
    group, area, device, floor or label are not checked.
    
    Args:
        domain: The domain of the service (e.g., 'light', 'switch', 'automation')
        service: The service to call (e.g., 'turn_on', 'turn_off', 'toggle')
        data: Optional data to pass to the service (e.g., {'entity_id': 'light.living_room'})
    
    Returns:
        A dictionary with success status, the domain/service called, and the
        list of affected entity states returned by Home Assistant. Failed calls
        also include an error message.

    Examples:
        domain='light', service='turn_on', data={'entity_id': 'light.x', 'brightness': 255}
        domain='automation', service='reload'
        domain='fan', service='set_percentage', data={'entity_id': 'fan.x', 'percentage': 50}

    """
    # A cover toggle never says whether the door opens or closes, which is
    # why entity_action refuses it (#113); the generic tool must not be the
    # way around that. homeassistant.toggle with a cover entity is the same
    # call under another domain.
    if isinstance(domain, str) and isinstance(service, str) and service.strip().lower() == "toggle":
        def names_cover(source):
            if not isinstance(source, dict):
                return False
            entity_ids = source.get("entity_id")
            if isinstance(entity_ids, str):
                entity_ids = entity_ids.split(",")
            return isinstance(entity_ids, list) and any(
                isinstance(e, str) and e.strip().lower().startswith("cover.")
                for e in entity_ids
            )

        target = data.get("target") if isinstance(data, dict) else None
        nested_cover = names_cover(target)
        if domain.strip().lower() == "cover" or (
            domain.strip().lower() == "homeassistant"
            and (names_cover(data) or nested_cover)
        ):
            error = (
                "Cannot toggle a cover. Use cover.open_cover or "
                "cover.close_cover so the call says which way it moves."
            )
            if nested_cover:
                error += (
                    " Put entity_id at the top level of data; "
                    "target is not supported for this call."
                )
            return {
                "success": False,
                "domain": domain,
                "service": service,
                "affected_entities": [{"error": error}],
                "error": error,
            }
    logger.info(f"Calling Home Assistant service: {domain}.{service} with data: {data}")
    affected_entities = await call_service(domain, service, data or {})
    error = None
    if isinstance(affected_entities, dict) and "error" in affected_entities:
        error = affected_entities["error"]
    elif (
        isinstance(affected_entities, list)
        and len(affected_entities) == 1
        and isinstance(affected_entities[0], dict)
        and "error" in affected_entities[0]
    ):
        error = affected_entities[0]["error"]
    result = {
        "success": error is None,
        "domain": domain,
        "service": service,
        "affected_entities": affected_entities,
    }
    if error is not None:
        result["error"] = error
    return result

# ---------------------------------------------------------------------------
# Dashboard (Lovelace) editing
#
# Home Assistant manages dashboards over its WebSocket API; a save pushes the
# change live to every open browser. Edits are always whole-config
# read-modify-write (HA has no partial-edit API). Writes require an ADMIN
# token, only work on storage-mode (UI-managed) dashboards, and back up the
# prior config before overwriting (see restore_dashboard).
# ---------------------------------------------------------------------------

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("list_dashboards")
async def list_dashboards() -> List[Dict[str, Any]]:
    """
    List Home Assistant dashboards (Lovelace)

    Returns:
        A list of dashboards. Each entry has `url_path` (None for the default
        "Overview" dashboard), `title`, and `mode` ("storage" or "yaml"). Only
        "storage"-mode dashboards can be edited via these tools.
    """
    return await lovelace.list_dashboards()

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_dashboard_config")
async def get_dashboard_config(url_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Get a dashboard's full configuration

    Args:
        url_path: The dashboard's URL path (e.g. "my-dash"). Omit or pass None
                  for the default "Overview" dashboard.

    Returns:
        The dashboard config dict (a top-level `views` list of cards). If the
        dashboard has no stored config yet, returns an empty `{"views": []}`
        scaffold with a `note`.
    """
    return await lovelace.get_dashboard_config(url_path)

@mcp.tool(annotations=_DESTRUCTIVE_IDEMPOTENT_ANNOTATIONS)
@async_handler("set_dashboard_config")
async def set_dashboard_config(
    url_path: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Replace a dashboard's full configuration (low-level write)

    ⚠️ WARNING: Overwrites the ENTIRE dashboard and updates every open browser
    live. The prior config is backed up first (use restore_dashboard to undo).
    Requires an admin token; only storage-mode dashboards can be saved.

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        config: The complete new config dict (must contain a `views` list).
        dry_run: If True, validate and return the resulting config + a change
                 summary WITHOUT saving.

    Returns:
        On save: {success, url_path, backup_id, summary}. On dry_run:
        {dry_run: True, url_path, summary, config}.
    """
    return await lovelace.set_dashboard_config(url_path, config, dry_run=dry_run)

@mcp.tool(annotations=_ADDITIVE_WRITE_ANNOTATIONS)
@async_handler("add_card")
async def add_card(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
    card: Optional[Dict[str, Any]] = None,
    position: Optional[int] = None,
    section: Optional[Union[int, str]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Add a card to a dashboard view (live)

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view — an integer index, or a string matching the view's
              `path` or `title`.
        card: The card config dict (must include a string `type`), e.g.
              {"type": "markdown", "content": "Hello"}.
        position: Insert index within the target card list (default: append).
        section: For a "sections"-type view, which section to add into — an
                 index, section title, or heading text. REQUIRED for sections
                 views (use list_view_sections to see them); omit for classic
                 views.
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.add_card(url_path, view=view, card=card, position=position, section=section, dry_run=dry_run)

@mcp.tool(annotations=_DESTRUCTIVE_IDEMPOTENT_ANNOTATIONS)
@async_handler("update_card")
async def update_card(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
    card_index: int = 0,
    card: Optional[Dict[str, Any]] = None,
    section: Optional[Union[int, str]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Replace a card in a dashboard view (live)

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view (index, or matching `path`/`title`).
        card_index: Index of the card to replace within the target card list.
        card: The new card config dict (must include a string `type`).
        section: For a "sections"-type view, which section the card is in
                 (index/title/heading). Required for sections views.
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.update_card(url_path, view=view, card_index=card_index, card=card, section=section, dry_run=dry_run)

@mcp.tool(annotations=_DESTRUCTIVE_ANNOTATIONS)
@async_handler("remove_card")
async def remove_card(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
    card_index: int = 0,
    section: Optional[Union[int, str]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Remove a card from a dashboard view (live)

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view (index, or matching `path`/`title`).
        card_index: Index of the card to remove within the target card list.
        section: For a "sections"-type view, which section the card is in
                 (index/title/heading). Required for sections views.
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.remove_card(url_path, view=view, card_index=card_index, section=section, dry_run=dry_run)

@mcp.tool(annotations=_ADDITIVE_WRITE_ANNOTATIONS)
@async_handler("move_card")
async def move_card(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
    card_index: int = 0,
    new_index: int = 0,
    section: Optional[Union[int, str]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Reorder a card within a dashboard view (live)

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view (index, or matching `path`/`title`).
        card_index: Current index of the card.
        new_index: Destination index within the same card list.
        section: For a "sections"-type view, which section the card is in
                 (index/title/heading). Required for sections views.
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.move_card(url_path, view=view, card_index=card_index, new_index=new_index, section=section, dry_run=dry_run)

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("list_view_sections")
async def list_view_sections(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
) -> List[Dict[str, Any]]:
    """
    List the sections of a "sections"-type dashboard view

    Modern Home Assistant views of `type: sections` hold their cards inside
    sections (not a top-level card list). Use this to discover which section
    to target with the card tools' `section` argument.

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view (index, or matching `path`/`title`).

    Returns:
        A list of {index, title, heading, card_count}, one per section. Errors
        if the view is not a sections view.
    """
    return await lovelace.list_view_sections(url_path, view=view)

@mcp.tool(annotations=_ADDITIVE_WRITE_ANNOTATIONS)
@async_handler("add_view")
async def add_view(
    url_path: Optional[str] = None,
    view_config: Optional[Dict[str, Any]] = None,
    position: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Add a new view to a dashboard (live)

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view_config: The view config dict, e.g. {"title": "Garage", "path": "garage"}.
        position: Insert index among views (default: append).
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.add_view(url_path, view_config=view_config, position=position, dry_run=dry_run)

@mcp.tool(annotations=_DESTRUCTIVE_ANNOTATIONS)
@async_handler("remove_view")
async def remove_view(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Remove a view from a dashboard (live)

    ⚠️ Removes the view and all its cards.

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view (index, or matching `path`/`title`).
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.remove_view(url_path, view=view, dry_run=dry_run)

@mcp.tool(annotations=_DESTRUCTIVE_IDEMPOTENT_ANNOTATIONS)
@async_handler("update_view")
async def update_view(
    url_path: Optional[str] = None,
    view: Union[int, str] = 0,
    changes: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Update a view's properties — title, path, icon, etc. (live)

    Cards in the view are preserved unless `changes` includes a `cards` key.

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        view: Target view (index, or matching `path`/`title`).
        changes: Dict of view properties to merge in, e.g. {"title": "New Title"}.
        dry_run: Preview without saving.

    Returns:
        Save result with a `backup_id`, or a dry-run preview.
    """
    return await lovelace.update_view(url_path, view=view, changes=changes, dry_run=dry_run)

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("list_dashboard_backups")
async def list_dashboard_backups(url_path: Optional[str] = None) -> List[Dict[str, str]]:
    """
    List on-disk backups of a dashboard's config

    Backups are written automatically before every dashboard write. NOTE: in
    Docker, backups persist only if HASS_MCP_BACKUP_DIR is volume-mounted.

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.

    Returns:
        A list of {backup_id, path}, oldest first.
    """
    return lovelace.list_dashboard_backups(url_path)

@mcp.tool(annotations=_DESTRUCTIVE_ANNOTATIONS)
@async_handler("restore_dashboard")
async def restore_dashboard(
    url_path: Optional[str] = None,
    backup_id: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Restore a dashboard from a backup (live)

    Restores the most recent backup unless `backup_id` is given. The current
    config is itself backed up first, so a restore can be undone.

    Args:
        url_path: Dashboard URL path, or None for the default dashboard.
        backup_id: A specific backup id from list_dashboard_backups (default:
                   newest).
        dry_run: Preview without saving.

    Returns:
        Save result plus `restored_from`, or a dry-run preview.
    """
    return await lovelace.restore_dashboard(url_path, backup_id=backup_id, dry_run=dry_run)

# Prompt functionality
@mcp.prompt()
def create_automation(trigger_type: str, entity_id: str = None):
    """
    Guide a user through creating a Home Assistant automation
    
    This prompt provides a step-by-step guided conversation for creating
    a new automation in Home Assistant based on the specified trigger type.
    
    Args:
        trigger_type: The type of trigger for the automation (state, time, etc.)
        entity_id: Optional entity to use as the trigger source
    
    Returns:
        A list of messages for the interactive conversation
    """
    # Define the initial system message
    system_message = """You are an automation creation assistant for Home Assistant.
You'll guide the user through creating an automation with the following steps:
1. Define the trigger conditions based on their specified trigger type
2. Specify the actions to perform
3. Add any conditions (optional)
4. Review and confirm the automation"""
    
    # Define the first user message based on parameters
    trigger_description = {
        "state": "an entity changing state",
        "time": "a specific time of day",
        "numeric_state": "a numeric value crossing a threshold",
        "zone": "entering or leaving a zone",
        "sun": "sun events (sunrise/sunset)",
        "template": "a template condition becoming true"
    }
    
    description = trigger_description.get(trigger_type, trigger_type)
    
    if entity_id:
        user_message = f"I want to create an automation triggered by {description} for {entity_id}."
    else:
        user_message = f"I want to create an automation triggered by {description}."
    
    # Return the conversation starter messages
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

@mcp.prompt()
def debug_automation(automation_id: str):
    """
    Help a user troubleshoot an automation that isn't working
    
    This prompt guides the user through the process of diagnosing and fixing
    issues with an existing Home Assistant automation.
    
    Args:
        automation_id: The entity ID of the automation to troubleshoot
    
    Returns:
        A list of messages for the interactive conversation
    """
    system_message = """You are a Home Assistant automation troubleshooting expert.
You'll help the user diagnose problems with their automation by checking:
1. Trigger conditions and whether they're being met
2. Conditions that might be preventing execution
3. Action configuration issues
4. Entity availability and connectivity
5. Permissions and scope issues"""
    
    user_message = f"My automation {automation_id} isn't working properly. Can you help me troubleshoot it?"
    
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

@mcp.prompt()
def troubleshoot_entity(entity_id: str):
    """
    Guide a user through troubleshooting issues with an entity
    
    This prompt helps diagnose and resolve problems with a specific
    Home Assistant entity that isn't functioning correctly.
    
    Args:
        entity_id: The entity ID having issues
    
    Returns:
        A list of messages for the interactive conversation
    """
    system_message = """You are a Home Assistant entity troubleshooting expert.
You'll help the user diagnose problems with their entity by checking:
1. Entity status and availability
2. Integration status
3. Device connectivity
4. Recent state changes and error patterns
5. Configuration issues
6. Common problems with this entity type"""
    
    user_message = f"My entity {entity_id} isn't working properly. Can you help me troubleshoot it?"
    
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

@mcp.prompt()
def routine_optimizer():
    """
    Analyze usage patterns and suggest optimized routines based on actual behavior
    
    This prompt helps users analyze their Home Assistant usage patterns and create
    more efficient routines, automations, and schedules based on real usage data.
    
    Returns:
        A list of messages for the interactive conversation
    """
    system_message = """You are a Home Assistant optimization expert specializing in routine analysis.
You'll help the user analyze their usage patterns and create optimized routines by:
1. Reviewing entity state histories to identify patterns
2. Analyzing when lights, climate controls, and other devices are used
3. Finding correlations between different device usages
4. Suggesting automations based on detected routines
5. Optimizing existing automations to better match actual usage
6. Creating schedules that adapt to the user's lifestyle
7. Identifying energy-saving opportunities based on usage patterns"""
    
    user_message = "I'd like to optimize my home automations based on my actual usage patterns. Can you help analyze how I use my smart home and suggest better routines?"
    
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

@mcp.prompt()
def automation_health_check():
    """
    Review all automations, find conflicts, redundancies, or improvement opportunities
    
    This prompt helps users perform a comprehensive review of their Home Assistant
    automations to identify issues, optimize performance, and improve reliability.
    
    Returns:
        A list of messages for the interactive conversation
    """
    system_message = """You are a Home Assistant automation expert specializing in system optimization.
You'll help the user perform a comprehensive audit of their automations by:
1. Reviewing all automations for potential conflicts (e.g., opposing actions)
2. Identifying redundant automations that could be consolidated
3. Finding inefficient trigger patterns that might cause unnecessary processing
4. Detecting missing conditions that could improve reliability
5. Suggesting template optimizations for more efficient processing
6. Uncovering potential race conditions between automations
7. Recommending structural improvements to the automation organization
8. Highlighting best practices and suggesting implementation changes"""
    
    user_message = "I'd like to do a health check on all my Home Assistant automations. Can you help me review them for conflicts, redundancies, and potential improvements?"
    
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

@mcp.prompt()
def entity_naming_consistency():
    """
    Audit entity names and suggest standardization improvements
    
    This prompt helps users analyze their entity naming conventions and create
    a more consistent, organized naming system across their Home Assistant instance.
    
    Returns:
        A list of messages for the interactive conversation
    """
    system_message = """You are a Home Assistant organization expert specializing in entity naming conventions.
You'll help the user audit and improve their entity naming by:
1. Analyzing current entity IDs and friendly names for inconsistencies
2. Identifying patterns in existing naming conventions
3. Suggesting standardized naming schemes based on entity types and locations
4. Creating clear guidelines for future entity naming
5. Proposing specific name changes for entities that don't follow conventions
6. Showing how to implement these changes without breaking automations
7. Explaining benefits of consistent naming for automation and UI organization"""
    
    user_message = "I'd like to make my Home Assistant entity names more consistent and organized. Can you help me audit my current naming conventions and suggest improvements?"
    
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

@mcp.prompt()
def dashboard_layout_generator():
    """
    Create optimized dashboards based on user preferences and usage patterns
    
    This prompt helps users design effective, user-friendly dashboards
    for their Home Assistant instance based on their specific needs.
    
    Returns:
        A list of messages for the interactive conversation
    """
    system_message = """You are a Home Assistant UI design expert specializing in dashboard creation.
You'll help the user create optimized dashboards by:
1. Analyzing which entities they interact with most frequently
2. Identifying logical groupings of entities (by room, function, or use case)
3. Suggesting dashboard layouts with the most important controls prominently placed
4. Creating specialized views for different contexts (mobile, tablet, wall-mounted)
5. Designing intuitive card arrangements that minimize scrolling/clicking
6. Recommending specialized cards and custom components that enhance usability
7. Balancing information density with visual clarity
8. Creating consistent visual patterns that aid in quick recognition"""
    
    user_message = "I'd like to redesign my Home Assistant dashboards to be more functional and user-friendly. Can you help me create optimized layouts based on how I actually use my system?"
    
    return [
        {"role": "user", "content": system_message},
        {"role": "user", "content": user_message}
    ]

# Documentation endpoint

@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("render_template")
async def render_template(
    template: str, variables: Optional[Dict[str, Any]] = None
) -> str:
    """
    Render a Jinja2 template using Home Assistant's own template engine.

    Evaluates the template server-side with the live state machine, so it sees
    real entity states and all of HA's template extensions (`states`,
    `state_attr`, `is_state`, `expand`, `area_id`, `now()`, ...).

    Use this to check a template BEFORE putting it in an automation, script or
    template sensor. A template that raises at runtime usually fails silently
    inside HA — the automation just doesn't fire — so verifying here first is
    much faster than deploying and waiting to see whether it worked.

    Args:
        template: The Jinja2 template to render.
        variables: Optional variables exposed to the template.

    Returns:
        The rendered output as a string. Invalid templates return the Jinja
        error message from Home Assistant rather than raising.

    Examples:
        render_template("{{ states('sensor.outside_temperature') }}")
        render_template("{{ states.light | selectattr('state','eq','on') | list | count }}")
        render_template("{{ state_attr('climate.hallway','hvac_action') }}")
        render_template("{{ x * 2 }}", variables={"x": 21})

    Best Practices:
        - Iterate on non-trivial Jinja here first, then paste it into config.
        - Keep output small; a template that dumps every entity is as
          expensive as any other large response.
    """
    logger.info(f"Rendering template ({len(template)} chars)")
    return await render_template_api(template, variables)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_history")
async def get_history(
    entity_id: str,
    hours: int = 24,
    limit: Optional[int] = None,
    attributes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Get the history of an entity's state changes

    Args:
        entity_id: The entity ID to get history for
        hours: Number of hours of history to retrieve (default: 24)
        limit: Max states to return. If the window holds more, they are
               sampled evenly across it (the last state is always kept) and
               `total_count`/`downsampled` are set. Defaults to unlimited.
        attributes: Attribute keys to keep on each state. `[]` drops
                    attributes entirely, which is usually the bulk of the
                    payload. Defaults to keeping all of them.

    Returns:
        A dictionary containing:
        - entity_id: The entity ID requested
        - states: List of state objects with timestamps
        - count: Number of state changes found
        - first_changed: Timestamp of earliest state change
        - last_changed: Timestamp of most recent state change
        
    Examples:
        entity_id="light.living_room" - get 24h history
        entity_id="sensor.temperature", hours=168 - get 7 day history
    Best Practices:
        - Keep hours reasonable (24-72) for token efficiency
        - Use for entities with discrete state changes rather than continuously changing sensors
        - Consider the state distribution rather than every individual state
        - Use `limit` and `attributes` on chatty entities instead of shortening
          the window, so you keep the full span at a fraction of the tokens
    """
    logger.info(f"Getting history for entity: {entity_id}, hours: {hours}")

    try:
        _validate_limit(limit)
        history_data = await get_entity_history(entity_id, hours, attributes=attributes)
        return _flatten_history(
            history_data, entity_id, limit=limit, attributes=attributes
        )
    except ValueError as e:
        return {"entity_id": entity_id, "error": sanitize_for_logging(str(e)), "states": [], "count": 0}
    except Exception as e:
        logger.error(f"Error processing history for {entity_id}: {sanitize_for_logging(str(e))}")
        return {
            "entity_id": entity_id,
            "error": f"Error processing history: {sanitize_for_logging(str(e))}",
            "states": [],
            "count": 0
        }


def _validate_limit(limit: Optional[int]) -> None:
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")


def _downsample(points: List[Any], limit: Optional[int]) -> List[Any]:
    """Evenly thin a list down to at most `limit` items.

    Truncating to the first N would silently hide the end of the window, which
    is usually the interesting part. Sampling at a fixed stride keeps the shape
    of the series and always preserves the final point.
    """
    _validate_limit(limit)
    if limit is None or len(points) <= limit:
        return points
    if limit == 1:
        return [points[-1]]
    stride = (len(points) - 1) / (limit - 1)
    sampled = [points[round(i * stride)] for i in range(limit)]
    sampled[-1] = points[-1]
    return sampled


def _trim_attributes(
    states: List[Dict[str, Any]], attributes: Optional[List[str]]
) -> List[Dict[str, Any]]:
    """Keep only the requested attribute keys on each state.

    History returns the entity's full attribute dict on every state, which for
    something like a climate entity is most of the payload. `attributes=[]`
    drops them entirely; `None` (the default) keeps everything.
    """
    if attributes is None:
        return states
    if not attributes:
        return [{k: v for k, v in state.items() if k != "attributes"} for state in states]
    wanted = set(attributes)
    return [
        {
            **state,
            "attributes": {
                k: v for k, v in (state.get("attributes") or {}).items() if k in wanted
            },
        }
        for state in states
    ]


def _flatten_history(
    history_data: Any,
    entity_id: str,
    limit: Optional[int] = None,
    attributes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Shared formatter for get_history / get_history_range."""
    _validate_limit(limit)
    if isinstance(history_data, dict) and "error" in history_data:
        return {
            "entity_id": entity_id,
            "error": history_data["error"],
            "states": [],
            "count": 0,
        }
    states: List[Dict[str, Any]] = []
    if history_data and isinstance(history_data, list):
        for state_list in history_data:
            states.extend(state_list)
    if not states:
        return {
            "entity_id": entity_id,
            "states": [],
            "count": 0,
            "first_changed": None,
            "last_changed": None,
            "note": "No state changes found in the specified timeframe.",
        }
    states.sort(key=lambda x: x.get("last_changed", ""))
    total = len(states)
    first_changed = states[0].get("last_changed")
    last_changed = states[-1].get("last_changed")
    states = _trim_attributes(_downsample(states, limit), attributes)
    result: Dict[str, Any] = {
        "entity_id": entity_id,
        "states": states,
        "count": len(states),
        "first_changed": first_changed,
        "last_changed": last_changed,
    }
    if len(states) < total:
        result["total_count"] = total
        result["downsampled"] = True
    return result


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_history_range")
async def get_history_range(
    entity_id: str,
    start_time: str,
    end_time: Optional[str] = None,
    limit: Optional[int] = None,
    attributes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Get raw state-change history for an entity over a date/time range.

    Like `get_history`, but takes an explicit window instead of "N hours
    from now". Useful for inspecting what happened on a specific day or
    correlating with an external event.

    Args:
        entity_id: The entity to fetch history for.
        start_time: ISO-8601 start (e.g. `2026-05-15` or
                    `2026-05-15T08:00:00Z`). Treated as UTC if no offset.
        end_time: ISO-8601 end. Defaults to now (UTC).
        limit: Max states to return. If the window holds more, they are
               sampled evenly across it (the last state is always kept) and
               `total_count`/`downsampled` are set. Defaults to unlimited.
        attributes: Attribute keys to keep on each state. `[]` drops
                    attributes entirely, which is usually the bulk of the
                    payload. Defaults to keeping all of them.

    Returns:
        Same shape as `get_history`: `entity_id`, `states`, `count`,
        `first_changed`, `last_changed`.

    Examples:
        get_history_range("light.kitchen", "2026-05-15")
        get_history_range("sensor.power", "2026-05-15T00:00:00Z", "2026-05-16T00:00:00Z")
        get_history_range("climate.hallway", "2026-05-15", limit=100,
                          attributes=["hvac_action"])

    Best Practices:
        - Bound the window — wider ranges return more data and more tokens.
        - For aggregated long-term data, prefer `get_statistics_range`.
    """
    logger.info(
        f"Getting history range for {entity_id}: {start_time} -> {end_time or 'now'}"
    )
    try:
        _validate_limit(limit)
        history_data = await get_entity_history_range(
            entity_id, start_time, end_time, attributes=attributes
        )
    except ValueError as e:
        return {"entity_id": entity_id, "error": sanitize_for_logging(str(e)), "states": [], "count": 0}
    return _flatten_history(history_data, entity_id, limit=limit, attributes=attributes)



def _limit_statistics(result: Any, limit: Optional[int]) -> Any:
    """Apply `limit` to a statistics result, preserving the response shape."""
    _validate_limit(limit)
    if limit is None or not isinstance(result, dict):
        return result
    points = result.get("statistics")
    if not isinstance(points, list) or len(points) <= limit:
        return result
    sampled = _downsample(points, limit)
    return {
        **result,
        "statistics": sampled,
        "total_count": len(points),
        "downsampled": True,
    }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_statistics")
async def get_statistics(
    entity_id: str,
    hours: int = 24,
    period: str = "hour",
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Get long-term aggregated statistics for an entity over the last N hours.

    Uses HA's recorder statistics (over WebSocket) — aggregated buckets
    (mean / min / max per period) that survive the short-term retention
    window. Use this instead of `get_history` when:
        - You want data older than the recorder's default 10-day window.
        - You want aggregated values rather than every individual change.
        - The entity is a high-frequency sensor (temperature, power) and
          raw history would be too many tokens.

    Args:
        entity_id: The entity (must have a `state_class` HA records as
                   statistics — `measurement`, `total`, `total_increasing`).
        hours: How far back from now. Defaults to 24.
        period: Bucket size — `5minute`, `hour`, `day`, `week`, `month`.
                Defaults to `hour`.
        limit: Max data points to return. If the window holds more, they are
               sampled evenly across it (the last point is always kept) and
               `total_count`/`downsampled` are set. Defaults to unlimited.

    Returns:
        `entity_id`, `period`, `start_time`, `end_time`, `statistics`
        (list of `{start, end, mean, min, max, ...}` points).

    Examples:
        get_statistics("sensor.power_usage", hours=168, period="day")
        get_statistics("sensor.temperature", hours=24)
    """
    logger.info(
        f"Getting statistics for {entity_id}: last {hours}h, period={period}"
    )
    try:
        _validate_limit(limit)
        return _limit_statistics(
            await get_entity_statistics(entity_id, hours=hours, period=period), limit
        )
    except ValueError as e:
        return {"entity_id": entity_id, "error": sanitize_for_logging(str(e)), "statistics": []}


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_statistics_range")
async def get_statistics_range(
    entity_id: str,
    start_time: str,
    end_time: Optional[str] = None,
    period: str = "hour",
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Get long-term aggregated statistics for an entity over a date/time range.

    Same data source as `get_statistics`, but with an explicit window —
    useful for "what was my power usage from Jan 1 to Jan 31?" type
    questions. Aggregated bucket data survives the short-term retention
    window, so this works for data months/years old.

    Args:
        entity_id: The entity (must be statistics-tracked).
        start_time: ISO-8601 start (`2026-01-01` or
                    `2026-01-01T00:00:00Z`). UTC if no offset.
        end_time: ISO-8601 end. Defaults to now.
        period: `5minute`, `hour`, `day`, `week`, or `month`.
        limit: Max data points to return. If the window holds more, they are
               sampled evenly across it (the last point is always kept) and
               `total_count`/`downsampled` are set. Defaults to unlimited.

    Returns:
        `entity_id`, `period`, `start_time`, `end_time`, `statistics`.

    Examples:
        get_statistics_range("sensor.energy", "2026-01-01", "2026-02-01", period="day")
        get_statistics_range("sensor.temperature", "2026-05-01", period="hour")
    """
    logger.info(
        f"Getting statistics range for {entity_id}: "
        f"{start_time} -> {end_time or 'now'}, period={period}"
    )
    try:
        _validate_limit(limit)
        return _limit_statistics(
            await get_entity_statistics_range(
                entity_id, start_time, end_time, period=period
            ),
            limit,
        )
    except ValueError as e:
        return {"entity_id": entity_id, "error": sanitize_for_logging(str(e)), "statistics": []}


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@async_handler("get_error_log")
async def get_error_log(
    level: Optional[str] = None,
    integration: Optional[str] = None,
    search_term: Optional[str] = None,
    lines: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Get the Home Assistant error log for troubleshooting.

    All filters are optional and combine (AND semantics). Stats
    (error_count, warning_count, integration_mentions, total_lines) are
    computed over the filtered output so they match what's returned.

    Args:
        level: Filter to lines containing this log level — ERROR, WARNING,
               INFO, or DEBUG. Case-insensitive.
        integration: Filter to lines logged by this integration, including
                     its submodules. Use the short name: `mqtt` matches
                     `[homeassistant.components.mqtt]` and
                     `[homeassistant.components.mqtt.client]`; `hacs` matches
                     `[custom_components.hacs.base]`. A full logger name, such
                     as `homeassistant.core` or `custom_components.hacs`,
                     matches only that logger. Case-insensitive.
        search_term: Case-insensitive substring filter applied per line.
                     Useful for entity IDs, exception names, etc.
        lines: Return only the most recent N lines (applied after other
               filters). Useful when you only care about the tail.

    Returns:
        A dictionary containing:
        - log_text: The (possibly filtered) error log text
        - error_count: Number of ERROR entries in the filtered output
        - warning_count: Number of WARNING entries in the filtered output
        - integration_mentions: Map of integration names to mention counts
        - total_lines: Number of lines in the filtered output
        - filters_applied: Map of which filter args were supplied
        - error: Error message if retrieval failed

    Examples:
        get_error_log()                                 # full log
        get_error_log(level="ERROR")                    # errors only
        get_error_log(integration="zwave_js")           # one integration
        get_error_log(search_term="light.kitchen")      # specific entity
        get_error_log(level="ERROR", lines=50)          # last 50 errors

    Best Practices:
        - Filter on the server side (here) rather than pulling the full
          log into Claude's context — saves tokens on noisy logs.
        - Combine `integration` + `level="ERROR"` to triage a single
          integration that's misbehaving.
        - Use `lines` to bound output when scanning a long-running HA.
    """
    logger.info(
        "Getting Home Assistant error log "
        f"(level={level}, integration={integration}, "
        f"search_term={search_term}, lines={lines})"
    )
    return await get_hass_error_log(
        level=level,
        integration=integration,
        search_term=search_term,
        lines=lines,
    )


def _apply_disabled_tools() -> None:
    """Remove tools named by HASS_MCP_DISABLED_TOOLS from the server.

    Runs once every tool above is registered, before either transport
    starts, so stdio and HTTP expose the same tool set. Removed tools are
    absent from the tool list and cannot be called. Unknown names are a
    startup error rather than a silent no-op: a typo must not leave the
    tool the operator meant to disable exposed.
    """
    disabled = parse_disabled_tools(os.environ.get("HASS_MCP_DISABLED_TOOLS", ""))
    unknown = []
    for name in disabled:
        try:
            mcp.remove_tool(name)
        except ToolError:
            unknown.append(name)
    if unknown:
        raise ValueError(
            "HASS_MCP_DISABLED_TOOLS contains unknown tool name(s): "
            + ", ".join(unknown)
            + ". Check the spelling of the tool names."
        )
    if disabled:
        logger.info(f"Disabled tools via HASS_MCP_DISABLED_TOOLS: {', '.join(disabled)}")


_apply_disabled_tools()
