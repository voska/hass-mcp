"""Camera API module for hass-mcp."""

import logging
from typing import Any

from app.config import HA_URL, get_ha_headers
from app.core import get_client
from app.core.websocket import ws_command

logger = logging.getLogger(__name__)

# Larger images are refused rather than sent to the model.
MAX_IMAGE_BYTES = 4 * 1024 * 1024


class CameraError(Exception):
    """Raised when a camera image cannot be fetched."""


async def list_cameras() -> list[dict[str, Any]]:
    """List the camera entities."""
    states = await ws_command("get_states")
    return [
        {
            "entity_id": state["entity_id"],
            "name": state.get("attributes", {}).get("friendly_name"),
            "state": state.get("state"),
        }
        for state in states or []
        if state.get("entity_id", "").startswith("camera.")
    ]


async def get_snapshot(entity_id: str) -> tuple[bytes, str]:
    """Fetch the current image of a camera.

    Returns:
        The image bytes and its format ("jpeg", "png"...).

    Raises:
        CameraError: If the entity is not a camera or the image cannot be fetched.
    """
    if not entity_id.startswith("camera.") or "/" in entity_id or "?" in entity_id:
        raise CameraError("entity_id must be a camera entity, e.g. 'camera.front_door'")
    client = await get_client()
    response = await client.get(
        f"{HA_URL}/api/camera_proxy/{entity_id}", headers=get_ha_headers(), timeout=30.0
    )
    if response.status_code == 404:
        raise CameraError(f"Camera {entity_id} not found")
    if response.status_code != 200:
        raise CameraError(f"Camera {entity_id} returned no image ({response.status_code})")
    content_type = str(response.headers.get("content-type", "image/jpeg")).split(";")[0]
    if not content_type.startswith("image/"):
        raise CameraError(f"Camera {entity_id} did not return an image ({content_type})")
    data = response.content
    if len(data) > MAX_IMAGE_BYTES:
        raise CameraError(f"The image of {entity_id} is too large ({len(data)} bytes)")
    return data, content_type.split("/", 1)[1]
