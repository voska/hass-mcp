"""Templates API module for hass-mcp.

This module provides functions for testing Jinja2 templates.
"""

import logging
import os
import re
from typing import Any, cast

from app.config import HA_URL, get_ha_headers
from app.core import get_client
from app.core.decorators import handle_api_errors
from app.core.redact import REDACTED

logger = logging.getLogger(__name__)

# A template can read any state and attribute, so it can read what the output redaction
# hides elsewhere (camera access tokens, signed picture URLs). HASS_MCP_TEMPLATES sets
# how far the template tool may go:
#   restricted (default) - templates naming credentials are refused, and long random
#                          values are removed from the result. A determined template can
#                          still transform a value so that it is not recognised.
#   off                  - the tool refuses every template.
#   unrestricted         - no check (results still pass the general redaction).
TEMPLATE_MODES = ("restricted", "off", "unrestricted")

_SENSITIVE_NAMES = re.compile(
    r"access_?token|entity_?picture|token|passw|passphrase|secret|api_?key|apikey|"
    r"credential|webhook|stream_?source|still_?image|authsig|private_?key|network_?key|"
    r"usercode|pin_?code"
)
# Quotes, concatenation and spacing are removed before looking for a name, so that
# 'access' ~ '_token' is seen as access_token.
_GLUE = re.compile(r"[\s'\"~+\\]|\\x[0-9a-f]{2}|\\u[0-9a-f]{4}", re.IGNORECASE)
# Camera and media player tokens are 64 hexadecimal characters. Device and entry IDs
# (32) and commit hashes (40) stay readable.
_RANDOM_VALUE = re.compile(r"\b[0-9a-fA-F]{48,}\b|\b[A-Za-z0-9_-]{64,}\b")


def template_mode() -> str:
    """Return the configured template mode (``restricted`` when unset or invalid)."""
    mode = os.environ.get("HASS_MCP_TEMPLATES", "restricted").strip().lower()
    return mode if mode in TEMPLATE_MODES else "restricted"


def check_template(template_string: str) -> str | None:
    """Return why a template is refused in the current mode, or None when it may run.

    Args:
        template_string: The Jinja2 template the client wants rendered.
    """
    mode = template_mode()
    if mode == "off":
        return "Template rendering is disabled on this server (HASS_MCP_TEMPLATES=off)."
    if mode == "unrestricted":
        return None
    if "\\" in template_string:
        return (
            "Refused: escape sequences are not accepted in templates on this server "
            "(HASS_MCP_TEMPLATES=restricted)."
        )
    match = _SENSITIVE_NAMES.search(_GLUE.sub("", template_string.lower()))
    if match:
        return (
            f"Refused: the template refers to a credential ('{match.group(0)}'). Templates "
            "cannot read tokens, passwords or signed URLs on this server "
            "(HASS_MCP_TEMPLATES=restricted)."
        )
    return None


def scrub_template_result(value: Any) -> Any:
    """Remove long random values (tokens) from a rendered template."""
    if template_mode() == "unrestricted":
        return value
    if isinstance(value, str):
        return _RANDOM_VALUE.sub(REDACTED, value)
    if isinstance(value, dict):
        return {k: scrub_template_result(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_template_result(v) for v in value]
    return value


@handle_api_errors
async def test_template(  # noqa: PT001 (function name not matching pytest naming convention)
    template_string: str,
    entity_context: dict[str, Any] | None = None,  # noqa: PT028
) -> dict[str, Any]:
    """
    Test Jinja2 template rendering.

    Args:
        template_string: The Jinja2 template string to test
        entity_context: Optional dictionary of entity IDs to provide as context
                         (e.g., {"entity_id": "light.living_room"})

    Returns:
        Dictionary containing:
        - result: The rendered template result
        - listeners: Entity listeners (if applicable)
        - error: Error message if template rendering failed

    Example response:
        {
            "result": "on",
            "listeners": {"all": True, "domains": [], "entities": ["light.living_room"]}
        }

    Examples:
        # Test a simple template
        result = await test_template("{{ states('sensor.temperature') }}")

        # Test with entity context
        result = await test_template(
            "{{ states('light.living_room') }}",
            {"entity_id": "light.living_room"}
        )

    Note:
        Template testing API might not be available in all Home Assistant versions.
        If unavailable, returns a helpful error message with status code 404.
        Templates are used for automation conditions and dynamic values.

    Best Practices:
        - Use templates to test dynamic values before using in automations
        - Test templates with entity context for entity-specific operations
        - Handle 404 errors gracefully (template API might not be available)
        - Use for debugging automation conditions
    """
    refusal = check_template(template_string)
    if refusal:
        return {"error": refusal}

    client = await get_client()

    payload: dict[str, Any] = {"template": template_string}
    if entity_context:
        payload["entity_id"] = entity_context

    response = await client.post(
        f"{HA_URL}/api/template",
        headers=get_ha_headers(),
        json=payload,
    )

    if response.status_code == 404:
        # Template API might not be available
        return {
            "error": "Template testing API not available in this Home Assistant version",
            "note": "Try using the script developer tools in Home Assistant UI",
            "template": template_string,
        }

    response.raise_for_status()
    return cast(dict[str, Any], scrub_template_result(response.json()))
