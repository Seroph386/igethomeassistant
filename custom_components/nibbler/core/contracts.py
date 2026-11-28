"""Strict contracts for structured Ollama output and handoff envelopes."""

from __future__ import annotations

from typing import Any

from .models import ALLOWED_ROUTES, ContractError, HandoffEnvelope, OllamaResponse

OLLAMA_FORMAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "route", "confidence"],
    "properties": {
        "schema_version": {"const": 1},
        "route": {"enum": list(ALLOWED_ROUTES)},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "target_text": {"type": ["string", "null"]},
        "effect_text": {"type": ["string", "null"]},
        "choice_index": {"type": ["integer", "null"], "minimum": 1},
        "reason": {"type": "string"},
    },
}

_OLLAMA_FIELDS = set(OLLAMA_FORMAT_SCHEMA["properties"])
_HANDOFF_FIELDS = {
    "schema_version",
    "kind",
    "event_id",
    "conversation_id",
    "origin_key",
    "equipment_key",
    "caller_key",
    "prompt_text",
    "target",
    "accepted_effect",
    "options",
    "reason",
    "created_at",
    "expires_at",
}
_HANDOFF_REQUIRED = {
    "kind",
    "event_id",
    "conversation_id",
    "origin_key",
    "prompt_text",
}


def validate_ollama_payload(
    payload: Any, *, allowed_routes: tuple[str, ...] = ALLOWED_ROUTES
) -> OllamaResponse:
    """Validate a model response before it can influence routing.

    The model may only return classification data. It cannot return entity IDs,
    service names, scripts, or executable targets.
    """

    if not isinstance(payload, dict):
        raise ContractError("Ollama response must be a JSON object")

    unknown = set(payload) - _OLLAMA_FIELDS
    if unknown:
        raise ContractError(f"Ollama response has unknown fields: {sorted(unknown)}")

    for required in OLLAMA_FORMAT_SCHEMA["required"]:
        if required not in payload:
            raise ContractError(f"Ollama response missing required field: {required}")

    if payload.get("schema_version") != 1:
        raise ContractError("unsupported Ollama response schema_version")

    route = payload.get("route")
    if route not in allowed_routes:
        raise ContractError(f"Ollama route is not allowed here: {route!r}")

    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise ContractError("Ollama confidence must be a number")
    if not 0.0 <= float(confidence) <= 1.0:
        raise ContractError("Ollama confidence must be between 0 and 1")

    for field_name in ("target_text", "effect_text", "reason"):
        value = payload.get(field_name)
        if value is not None and not isinstance(value, str):
            raise ContractError(f"Ollama {field_name} must be a string or null")

    choice_index = payload.get("choice_index")
    if choice_index is not None and (
        not isinstance(choice_index, int) or isinstance(choice_index, bool)
    ):
        raise ContractError("Ollama choice_index must be an integer or null")

    return OllamaResponse.from_dict(payload)


def validate_handoff_payload(payload: Any) -> HandoffEnvelope:
    """Validate a structured handoff envelope before it seeds session state."""

    if not isinstance(payload, dict):
        raise ContractError("handoff payload must be a JSON object")
    unknown = set(payload) - _HANDOFF_FIELDS
    if unknown:
        raise ContractError(f"handoff payload has unknown fields: {sorted(unknown)}")
    missing = _HANDOFF_REQUIRED - set(payload)
    if missing:
        raise ContractError(f"handoff payload missing required fields: {sorted(missing)}")
    if int(payload.get("schema_version", 1)) != 1:
        raise ContractError("unsupported handoff schema_version")
    return HandoffEnvelope.from_dict(payload)


def build_classification_system_prompt(capabilities: dict[str, Any]) -> str:
    """Build a bounded, tool-free classification prompt.

    ``capabilities`` must already be filtered by the caller's authorization and
    must contain only short labels. No entity IDs, service names or endpoints
    are included.
    """

    options = capabilities.get("options", [])
    targets = capabilities.get("targets", [])
    if not isinstance(options, list) or not isinstance(targets, list):
        raise ContractError("capabilities options and targets must be lists")

    option_text = ", ".join(str(item) for item in options[:20]) or "none"
    target_text = ", ".join(str(item) for item in targets[:10]) or "none"

    return (
        "Classify the user's wording. Return only the declared JSON schema. "
        "Never invent entity IDs, services or options. Map wording only to the "
        "supplied candidates. If unsure, choose clarify with low confidence.\n"
        f"Available targets: {target_text}\n"
        f"Available options: {option_text}\n"
        "Routes: lighting_apply, lighting_discover, followup_ordinal, "
        "followup_replace, native_or_unrelated, clarify, refuse."
    )
