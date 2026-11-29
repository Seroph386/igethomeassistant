"""Configuration validation shared by the config and options flows.

This module has no Home Assistant imports so the offline harness, the integration
and the compatibility tests can all use the same normalization rules. No
household identifiers, endpoints, labels, scripts or entity IDs are built in;
every value arrives from the config entry or the flow form.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping
from urllib.parse import urlsplit

from .const import (
    CONF_ALLOWLIST,
    CONF_APPLY_DISABLED,
    CONF_AUTHORIZATION_SOURCE,
    CONF_AUTHORIZED_ENTITY_IDS,
    CONF_DEVICE_MODEL,
    CONF_EFFECTS,
    CONF_EFFECT_METADATA_JSON,
    CONF_KNOWN_TARGETS,
    CONF_KNOWN_TARGETS_JSON,
    CONF_MAX_CHOICES,
    CONF_MOCK_OLLAMA,
    CONF_NAME,
    CONF_OLLAMA_BASE_URL,
    CONF_OLLAMA_KEEP_ALIVE,
    CONF_OLLAMA_MODEL,
    CONF_OLLAMA_NUM_CTX,
    CONF_OLLAMA_NUM_PREDICT,
    CONF_OLLAMA_TEMPERATURE,
    CONF_RESPONSE_MODE,
    CONF_SCRIPT_APPLY,
    CONF_SCRIPT_APPLY_ONE,
    CONF_SCRIPT_DISCOVERY,
    CONF_SCRIPT_RESOLVE,
    CONF_SESSION_TTL,
    DEFAULT_MAX_CHOICES,
    DEFAULT_NAME,
    DEFAULT_RESPONSE_MODE,
    DEFAULT_SCRIPT_APPLY,
    DEFAULT_SCRIPT_APPLY_ONE,
    DEFAULT_SCRIPT_DISCOVERY,
    DEFAULT_SCRIPT_RESOLVE,
    DEFAULT_SESSION_TTL,
)
from .core.capabilities.metadata import EffectMetadataStore
from .core.models import AuthorizationBoundary
from .core.response_policy import ResponsePolicyConfig

_ENTITY_ID_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
_TARGET_SOURCES = frozenset({"explicit", "satellite", "configured", "handoff", "stage4j"})

CONFIG_FIELDS: tuple[str, ...] = (
    CONF_NAME,
    CONF_OLLAMA_BASE_URL,
    CONF_OLLAMA_MODEL,
    CONF_AUTHORIZATION_SOURCE,
    CONF_AUTHORIZED_ENTITY_IDS,
    CONF_ALLOWLIST,
    CONF_KNOWN_TARGETS_JSON,
    CONF_EFFECTS,
    CONF_EFFECT_METADATA_JSON,
    CONF_DEVICE_MODEL,
    CONF_SCRIPT_RESOLVE,
    CONF_SCRIPT_DISCOVERY,
    CONF_SCRIPT_APPLY,
    CONF_SCRIPT_APPLY_ONE,
    CONF_SESSION_TTL,
    CONF_MAX_CHOICES,
    CONF_OLLAMA_NUM_CTX,
    CONF_OLLAMA_TEMPERATURE,
    CONF_OLLAMA_NUM_PREDICT,
    CONF_OLLAMA_KEEP_ALIVE,
    CONF_RESPONSE_MODE,
)

OPTION_FIELDS: tuple[str, ...] = (
    CONF_NAME,
    CONF_ALLOWLIST,
    CONF_KNOWN_TARGETS_JSON,
    CONF_EFFECTS,
    CONF_EFFECT_METADATA_JSON,
    CONF_DEVICE_MODEL,
    CONF_SCRIPT_RESOLVE,
    CONF_SCRIPT_DISCOVERY,
    CONF_SCRIPT_APPLY,
    CONF_SCRIPT_APPLY_ONE,
    CONF_SESSION_TTL,
    CONF_MAX_CHOICES,
    CONF_OLLAMA_MODEL,
    CONF_OLLAMA_NUM_CTX,
    CONF_OLLAMA_TEMPERATURE,
    CONF_OLLAMA_NUM_PREDICT,
    CONF_OLLAMA_KEEP_ALIVE,
    CONF_RESPONSE_MODE,
)


def _split_csv(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = str(value).split(",")
    return tuple(str(item).strip() for item in items if str(item).strip())


def _require_entity_id(value: Any) -> str:
    entity_id = str(value or "").strip().lower()
    if not _ENTITY_ID_RE.match(entity_id):
        raise ValueError("invalid entity id")
    return entity_id


def _validate_base_url(value: Any) -> str:
    base_url = str(value or "").strip()
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Ollama base URL must be an http(s) URL")
    if any(character.isspace() for character in base_url) or "@" in parsed.netloc:
        raise ValueError("Ollama base URL must not contain whitespace or credentials")
    return base_url.rstrip("/")


def _parse_authorization_source(value: Any) -> tuple[str, str]:
    source = str(value or "").strip()
    if not source.startswith("label:"):
        raise ValueError("authorization source must be a label:<id> string")
    source_id = source.split(":", 1)[1].strip()
    if not source_id:
        raise ValueError("authorization source label id is required")
    return "label", source_id


def _parse_targets(value: Any) -> dict[str, dict[str, str]]:
    if isinstance(value, str):
        try:
            raw = json.loads(value or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError("known targets must be valid JSON") from exc
    elif isinstance(value, Mapping):
        raw = dict(value)
    else:
        raise ValueError("known targets must be a JSON object")
    if not isinstance(raw, dict):
        raise ValueError("known targets must be a JSON object")

    targets: dict[str, dict[str, str]] = {}
    for label, item in raw.items():
        if not isinstance(label, str) or not label.strip():
            raise ValueError("known target label must be a non-empty string")
        if not isinstance(item, Mapping):
            raise ValueError("known target entry must be an object")
        entity_id = _require_entity_id(item.get("entity_id"))
        friendly_name = str(item.get("friendly_name") or label).strip()
        original_text = str(item.get("original_text") or label).strip()
        source = str(item.get("source") or "configured")
        if source not in _TARGET_SOURCES:
            raise ValueError("known target source is not supported")
        targets[label.strip()] = {
            "entity_id": entity_id,
            "friendly_name": friendly_name,
            "source": source,
            "original_text": original_text,
        }
    return targets


def _optional_int(value: Any, name: str, minimum: int, maximum: int) -> int | None:
    if value in (None, ""):
        return None
    parsed = int(value)
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} is outside its allowed range")
    return parsed


def _optional_float(value: Any, name: str, minimum: float, maximum: float) -> float | None:
    if value in (None, ""):
        return None
    parsed = float(value)
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} is outside its allowed range")
    return parsed


def normalize_settings(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize flow input into portable config-entry data."""

    name = str(payload.get(CONF_NAME, DEFAULT_NAME) or DEFAULT_NAME).strip()
    if not name or len(name) > 80:
        raise ValueError("name must be between 1 and 80 characters")
    base_url = _validate_base_url(payload.get(CONF_OLLAMA_BASE_URL))
    model = str(payload.get(CONF_OLLAMA_MODEL, "")).strip()
    auth_source = str(payload.get(CONF_AUTHORIZATION_SOURCE, "")).strip()
    authorized = tuple(
        _require_entity_id(item)
        for item in _split_csv(payload.get(CONF_AUTHORIZED_ENTITY_IDS))
    )
    allowlist = tuple(
        _require_entity_id(item) for item in _split_csv(payload.get(CONF_ALLOWLIST))
    )
    _parse_authorization_source(auth_source)

    if not model:
        raise ValueError("Ollama model is required")
    if not authorized:
        raise ValueError("at least one authorized entity is required")
    if allowlist and not set(allowlist).issubset(set(authorized)):
        raise ValueError("allowlist may only restrict script authorization")

    # The options form always submits the JSON field. Prefer it over a
    # previously normalized dict so edits are not silently discarded.
    targets_value = payload.get(CONF_KNOWN_TARGETS_JSON)
    if targets_value is None:
        targets_value = payload.get(CONF_KNOWN_TARGETS, {})
    targets = _parse_targets(targets_value)

    effects = _split_csv(payload.get(CONF_EFFECTS))
    if not effects or len(effects) > 20:
        raise ValueError("between 1 and 20 effects are required")
    if len(set(effect.lower() for effect in effects)) != len(effects):
        raise ValueError("effects must be unique")

    metadata_store = EffectMetadataStore.from_dicts(
        payload.get(CONF_EFFECT_METADATA_JSON, "[]")
    )
    metadata_entries = metadata_store.to_dicts()
    if len(metadata_entries) > 100:
        raise ValueError("effect metadata must contain at most 100 entries")
    device_model = str(payload.get(CONF_DEVICE_MODEL, "") or "").strip()
    if len(device_model) > 80:
        raise ValueError("device model must be at most 80 characters")

    ttl = _optional_int(
        payload.get(CONF_SESSION_TTL, DEFAULT_SESSION_TTL), CONF_SESSION_TTL, 1, 300
    )
    if ttl is None:
        ttl = DEFAULT_SESSION_TTL
    max_choices = _optional_int(
        payload.get(CONF_MAX_CHOICES, DEFAULT_MAX_CHOICES), CONF_MAX_CHOICES, 1, 10
    )
    if max_choices is None:
        max_choices = DEFAULT_MAX_CHOICES
    response_mode = ResponsePolicyConfig.from_dict(
        {"mode": payload.get(CONF_RESPONSE_MODE, DEFAULT_RESPONSE_MODE)}
    ).mode

    scripts = {
        "resolve": _require_entity_id(payload.get(CONF_SCRIPT_RESOLVE, DEFAULT_SCRIPT_RESOLVE)),
        "discovery": _require_entity_id(
            payload.get(CONF_SCRIPT_DISCOVERY, DEFAULT_SCRIPT_DISCOVERY)
        ),
        "apply": _require_entity_id(payload.get(CONF_SCRIPT_APPLY, DEFAULT_SCRIPT_APPLY)),
        "apply_one": _require_entity_id(
            payload.get(CONF_SCRIPT_APPLY_ONE, DEFAULT_SCRIPT_APPLY_ONE)
        ),
    }

    normalized: dict[str, Any] = {
        CONF_NAME: name,
        CONF_OLLAMA_BASE_URL: base_url,
        CONF_OLLAMA_MODEL: model,
        CONF_AUTHORIZATION_SOURCE: auth_source,
        CONF_AUTHORIZED_ENTITY_IDS: list(authorized),
        CONF_ALLOWLIST: list(allowlist),
        CONF_KNOWN_TARGETS: targets,
        CONF_EFFECTS: list(effects),
        CONF_EFFECT_METADATA_JSON: metadata_entries,
        CONF_DEVICE_MODEL: device_model,
        **{f"script_{key}": value for key, value in scripts.items()},
        CONF_SESSION_TTL: ttl,
        CONF_MAX_CHOICES: max_choices,
        CONF_RESPONSE_MODE: response_mode,
        CONF_MOCK_OLLAMA: True,
        CONF_APPLY_DISABLED: True,
    }

    for key, minimum, maximum, caster in (
        (CONF_OLLAMA_NUM_CTX, 512, 131072, _optional_int),
        (CONF_OLLAMA_NUM_PREDICT, 1, 4096, _optional_int),
        (CONF_OLLAMA_TEMPERATURE, 0.0, 2.0, _optional_float),
    ):
        value = caster(payload.get(key), key, minimum, maximum)
        if value is not None:
            normalized[key] = value

    keep_alive = str(payload.get(CONF_OLLAMA_KEEP_ALIVE, "") or "").strip()
    if keep_alive:
        normalized[CONF_OLLAMA_KEEP_ALIVE] = keep_alive

    return normalized


def effective_settings(
    data: Mapping[str, Any], options: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Merge stored connection data with mutable options, then normalize."""

    merged: dict[str, Any] = dict(data)
    if options:
        protected = {
            CONF_AUTHORIZED_ENTITY_IDS,
            CONF_AUTHORIZATION_SOURCE,
            CONF_OLLAMA_BASE_URL,
            CONF_MOCK_OLLAMA,
            CONF_APPLY_DISABLED,
        }
        for key, value in options.items():
            if key in protected:
                continue
            merged[key] = value
    return normalize_settings(merged)


def authorization_boundary(settings: Mapping[str, Any]) -> AuthorizationBoundary:
    """Build the configured authorization boundary from normalized settings."""

    source_type, source_id = _parse_authorization_source(settings[CONF_AUTHORIZATION_SOURCE])
    entities = frozenset(
        _require_entity_id(item) for item in settings[CONF_AUTHORIZED_ENTITY_IDS]
    )
    allowlist = frozenset(_require_entity_id(item) for item in settings[CONF_ALLOWLIST])
    return AuthorizationBoundary(
        source_type=source_type,
        source_id=source_id,
        entity_ids=entities,
        allowlist=allowlist,
    )


def option_suggestions(
    data: Mapping[str, Any], options: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Turn normalized stored settings back into editable form values."""

    merged = effective_settings(data, options)
    suggestions: dict[str, Any] = {key: merged[key] for key in OPTION_FIELDS if key in merged}
    suggestions[CONF_KNOWN_TARGETS_JSON] = json.dumps(
        merged[CONF_KNOWN_TARGETS], sort_keys=True, separators=(",", ":")
    )
    suggestions[CONF_EFFECT_METADATA_JSON] = json.dumps(
        merged[CONF_EFFECT_METADATA_JSON], sort_keys=True, separators=(",", ":")
    )
    suggestions[CONF_ALLOWLIST] = ", ".join(merged[CONF_ALLOWLIST])
    suggestions[CONF_EFFECTS] = ", ".join(merged[CONF_EFFECTS])
    suggestions.pop(CONF_OLLAMA_BASE_URL, None)
    suggestions.pop(CONF_AUTHORIZATION_SOURCE, None)
    suggestions.pop(CONF_AUTHORIZED_ENTITY_IDS, None)
    return suggestions
