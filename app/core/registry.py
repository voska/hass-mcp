"""Tool registration with read/write classification.

Every tool is declared as a read or a write. In read-only mode
(``HASS_MCP_READ_ONLY=true``) write tools are not exposed to the MCP client at all, and
tools that mix both refuse their write actions before doing anything.

The transport guard in ``app.core.readonly`` remains the actual guarantee; this module
keeps the tool list honest so a model does not see tools it cannot use.
"""

import functools
import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from app.core.decorators import async_handler
from app.core.readonly import READ_ONLY_MESSAGE, is_read_only

logger = logging.getLogger(__name__)

READ = "read"
WRITE = "write"

# name -> {"access": ..., "registered": bool, "write_actions": {...}}
TOOL_REGISTRY: dict[str, dict[str, Any]] = {}


def _guard_write_actions(
    func: Callable[..., Awaitable[Any]], write_actions: dict[str, Iterable[str]]
) -> Callable[..., Awaitable[Any]]:
    """Wrap a mixed tool so its write actions are refused."""
    signature = inspect.signature(func)
    blocked = {param: frozenset(values) for param, values in write_actions.items()}

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        bound = signature.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        for param, values in blocked.items():
            value = bound.arguments.get(param)
            if value in values:
                return {"error": f"{READ_ONLY_MESSAGE} ({param}='{value}' is a write)"}
        return await func(*args, **kwargs)

    return wrapper


def register_tool(
    mcp: Any,
    name: str,
    func: Callable[..., Awaitable[Any]],
    access: str = READ,
    write_actions: dict[str, Iterable[str]] | None = None,
) -> bool:
    """Register a tool with the MCP server, honouring read-only mode.

    Args:
        mcp: The FastMCP instance.
        name: Label used for logging. The MCP tool name is the function name.
        func: The tool function.
        access: ``READ`` or ``WRITE``.
        write_actions: For a tool that mixes reads and writes: parameter name mapped to
            the values that write, e.g. ``{"action": ["fire"]}``.

    Returns:
        True if the tool was registered, False if read-only mode hid it.
    """
    if access not in (READ, WRITE):
        raise ValueError(f"Invalid access '{access}' for tool {name}")

    read_only = is_read_only()
    registered = not (read_only and access == WRITE)
    tool_name = getattr(func, "__name__", name)
    TOOL_REGISTRY[tool_name] = {
        "access": access,
        "registered": registered,
        "write_actions": {k: sorted(v) for k, v in (write_actions or {}).items()},
    }
    if not registered:
        logger.info(f"Read-only mode: tool {tool_name} is not exposed")
        return False

    target = func
    if read_only and write_actions:
        target = _guard_write_actions(func, write_actions)
    mcp.tool()(async_handler(name)(target))
    return True


def get_registry_summary() -> dict[str, Any]:
    """Describe the server mode and which tools are exposed or hidden."""
    return {
        "read_only": is_read_only(),
        "tools_exposed": sorted(n for n, t in TOOL_REGISTRY.items() if t["registered"]),
        "tools_hidden": sorted(n for n, t in TOOL_REGISTRY.items() if not t["registered"]),
        "restricted_actions": {
            n: t["write_actions"]
            for n, t in sorted(TOOL_REGISTRY.items())
            if t["registered"] and t["write_actions"] and is_read_only()
        },
    }
