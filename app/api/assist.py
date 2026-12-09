"""Assist pipelines API module for hass-mcp (voice assistants)."""

import logging
from typing import Any

from app.core.decorators import handle_api_errors
from app.core.websocket import NULL, ws_command

logger = logging.getLogger(__name__)

PIPELINE_FIELDS = (
    "name",
    "language",
    "conversation_engine",
    "conversation_language",
    "stt_engine",
    "stt_language",
    "tts_engine",
    "tts_language",
    "tts_voice",
    "wake_word_entity",
    "wake_word_id",
    "prefer_local_intents",
)
REQUIRED_FIELDS = ("name", "language", "conversation_engine")


@handle_api_errors
async def list_pipelines() -> list[dict[str, Any]]:
    """List the Assist pipelines; the preferred one is marked."""
    result = await ws_command("assist_pipeline/pipeline/list") or {}
    preferred = result.get("preferred_pipeline")
    return [{**p, "preferred": p.get("id") == preferred} for p in result.get("pipelines", [])]


@handle_api_errors
async def get_pipeline(pipeline_id: str) -> dict[str, Any]:
    """Get one Assist pipeline."""
    return await ws_command("assist_pipeline/pipeline/get", pipeline_id=pipeline_id)


def _fields(source: dict[str, Any]) -> dict[str, Any]:
    return {field: source.get(field) for field in PIPELINE_FIELDS if field in source}


def _complete(values: dict[str, Any]) -> dict[str, Any]:
    """Home Assistant wants every field, null when unused."""
    full = {field: values.get(field) for field in PIPELINE_FIELDS}
    full["conversation_language"] = full["conversation_language"] or full["language"]
    full["prefer_local_intents"] = bool(full["prefer_local_intents"])
    return full


@handle_api_errors
async def create_pipeline(config: dict[str, Any]) -> dict[str, Any]:
    """Create an Assist pipeline.

    Args:
        config: name, language and conversation_engine are required; stt_engine,
            stt_language, tts_engine, tts_language, tts_voice, wake_word_entity,
            wake_word_id and prefer_local_intents are optional.
    """
    missing = [field for field in REQUIRED_FIELDS if not config.get(field)]
    unknown = sorted(set(config) - set(PIPELINE_FIELDS))
    if missing or unknown:
        return {"error": f"Missing: {missing or 'none'}; unknown fields: {unknown or 'none'}"}
    return await ws_command("assist_pipeline/pipeline/create", **_null(_complete(config)))


@handle_api_errors
async def update_pipeline(pipeline_id: str, config: dict[str, Any]) -> dict[str, Any]:
    """Change some fields of an Assist pipeline; the others keep their value."""
    unknown = sorted(set(config) - set(PIPELINE_FIELDS))
    if unknown or not config:
        return {"error": f"Give fields among {PIPELINE_FIELDS}; unknown: {unknown or 'none'}"}
    current = await ws_command("assist_pipeline/pipeline/get", pipeline_id=pipeline_id)
    merged = _complete({**_fields(current or {}), **config})
    return await ws_command(
        "assist_pipeline/pipeline/update", pipeline_id=pipeline_id, **_null(merged)
    )


def _null(values: dict[str, Any]) -> dict[str, Any]:
    """ws_command drops None; these fields must be sent as JSON null."""
    return {key: NULL if value is None else value for key, value in values.items()}


@handle_api_errors
async def delete_pipeline(pipeline_id: str) -> dict[str, Any]:
    """Delete an Assist pipeline."""
    await ws_command("assist_pipeline/pipeline/delete", pipeline_id=pipeline_id)
    return {"status": "deleted", "pipeline_id": pipeline_id}


@handle_api_errors
async def set_preferred_pipeline(pipeline_id: str) -> dict[str, Any]:
    """Make a pipeline the preferred one."""
    await ws_command("assist_pipeline/pipeline/set_preferred", pipeline_id=pipeline_id)
    return {"status": "preferred", "pipeline_id": pipeline_id}
