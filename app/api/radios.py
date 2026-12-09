"""Radio networks API module for hass-mcp: Zigbee (ZHA), Z-Wave JS, Thread.

Read-only: the state of each network and its devices. Network keys are never returned.
"""

import logging
import re
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import HassWebSocketError, ws_command

logger = logging.getLogger(__name__)

RADIOS = ("zha", "zwave_js", "thread")
ZHA_DEVICE_FIELDS = (
    "ieee",
    "nwk",
    "name",
    "user_given_name",
    "manufacturer",
    "model",
    "device_type",
    "power_source",
    "lqi",
    "rssi",
    "last_seen",
    "available",
    "quirk_applied",
    "area_id",
    "device_reg_id",
)


# Network keys and credentials: whoever holds them can join or decrypt the network.
_KEY_MATERIAL = re.compile(r"key|tlv|pskc|secret|password|passphrase|token|credential", re.I)


def _strip_keys(value: Any) -> Any:
    """Remove key material from a radio answer, at any depth."""
    if isinstance(value, dict):
        return {k: _strip_keys(v) for k, v in value.items() if not _KEY_MATERIAL.search(str(k))}
    if isinstance(value, list):
        return [_strip_keys(item) for item in value]
    return value


async def _entries(domain: str) -> list[dict[str, Any]]:
    entries = await ws_command("config_entries/get")
    return [entry for entry in entries or [] if entry.get("domain") == domain]


async def _optional(command: str, **payload: Any) -> Any:
    """Run a command that only exists when its integration is loaded."""
    try:
        return _strip_keys(await ws_command(command, **payload))
    except HassWebSocketError as e:
        return {"error": str(e)}


async def _zha(include_devices: bool) -> dict[str, Any]:
    result: dict[str, Any] = {"network": await _optional("zha/network/settings")}
    devices = await _optional("zha/devices")
    if isinstance(devices, dict):
        result["devices"] = devices
        return result
    result["device_count"] = len(devices)
    result["unavailable"] = [
        d.get("user_given_name") or d.get("name") for d in devices if d.get("available") is False
    ]
    if include_devices:
        result["devices"] = [{f: d.get(f) for f in ZHA_DEVICE_FIELDS} for d in devices]
    return result


async def _zwave(entry_id: str, include_devices: bool) -> dict[str, Any]:
    status = await _optional("zwave_js/network_status", entry_id=entry_id)
    if "error" in status:
        return status
    controller = dict(status.get("controller") or {})
    nodes = controller.pop("nodes", [])
    controller.pop("supported_function_types", None)
    result = {
        "client": status.get("client"),
        "controller": controller,
        "node_count": len(nodes),
        "not_ready": [n.get("node_id") for n in nodes if not n.get("ready")],
        "dead": [n.get("node_id") for n in nodes if n.get("status") == 3],  # noqa: PLR2004
    }
    if include_devices:
        result["nodes"] = nodes
    return result


@handle_api_errors
async def get_radio_info(radio: str | None = None, include_devices: bool = False) -> dict[str, Any]:
    """Get the state of the radio networks.

    Args:
        radio: "zha", "zwave_js" or "thread"; every configured one when omitted.
        include_devices: Also list the devices (ZHA) or nodes (Z-Wave) with their link
            quality and availability.
    """
    if radio and radio not in RADIOS:
        return {"error": f"radio must be one of {', '.join(RADIOS)}"}
    result: dict[str, Any] = {}
    for name in [radio] if radio else RADIOS:
        entries = await _entries("otbr" if name == "thread" else name)
        if name != "thread" and not entries:
            if radio:
                return {"error": f"{name} is not configured on this Home Assistant"}
            continue
        states = [entry.get("state") for entry in entries]
        if name != "thread" and "loaded" not in states:
            result[name] = {
                "entry_states": states,
                "error": f"{name} is configured but not loaded, so its network cannot be read",
            }
            continue
        if name == "zha":
            result[name] = {"entry_states": states, **(await _zha(include_devices))}
        elif name == "zwave_js":
            result[name] = {
                "entry_states": states,
                "networks": [await _zwave(e["entry_id"], include_devices) for e in entries],
            }
        else:
            datasets = await _optional("thread/list_datasets")
            if isinstance(datasets, dict) and "error" in datasets and not radio:
                continue
            result[name] = {"datasets": datasets, "border_routers": await _optional("otbr/info")}
    return result
