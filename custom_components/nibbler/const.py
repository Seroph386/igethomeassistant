"""Constants for the Nibbler integration foundation."""

from __future__ import annotations

DOMAIN = "nibbler"
VERSION = "0.0.0.dev0"

CONF_NAME = "name"
CONF_CONFIG_ENTRY_ID = "config_entry_id"
CONF_HANDOFF = "handoff"

CONF_OLLAMA_BASE_URL = "ollama_base_url"
CONF_OLLAMA_MODEL = "ollama_model"
CONF_OLLAMA_NUM_CTX = "ollama_num_ctx"
CONF_OLLAMA_TEMPERATURE = "ollama_temperature"
CONF_OLLAMA_NUM_PREDICT = "ollama_num_predict"
CONF_OLLAMA_KEEP_ALIVE = "ollama_keep_alive"

CONF_AUTHORIZATION_SOURCE = "authorization_source"
CONF_AUTHORIZED_ENTITY_IDS = "authorized_entity_ids"
CONF_ALLOWLIST = "allowlist"
CONF_KNOWN_TARGETS = "known_targets"
CONF_KNOWN_TARGETS_JSON = "known_targets_json"
CONF_EFFECTS = "effects"
CONF_EFFECT_METADATA_JSON = "effect_metadata_json"
CONF_DEVICE_MODEL = "device_model"

CONF_SCRIPT_RESOLVE = "script_resolve"
CONF_SCRIPT_DISCOVERY = "script_discovery"
CONF_SCRIPT_APPLY = "script_apply"
CONF_SCRIPT_APPLY_ONE = "script_apply_one"

CONF_SESSION_TTL = "session_ttl"
CONF_MAX_CHOICES = "max_choices"
CONF_MOCK_OLLAMA = "mock_ollama"
CONF_APPLY_DISABLED = "apply_disabled"

# Stage 4R: portable response steering, independent of inference/authorization.
CONF_RESPONSE_MODE = "response_mode"
DEFAULT_RESPONSE_MODE = "verbose"

SERVICE_RECORD_OUTCOME = "record_outcome"

FIELD_OUTCOME_ID = "outcome_id"
FIELD_CONVERSATION_ID = "conversation_id"
FIELD_ORIGIN_KIND = "origin_kind"
FIELD_ORIGIN_ID = "origin_id"
FIELD_KIND = "kind"
FIELD_PROMPT_TEXT = "prompt_text"
FIELD_TARGET = "target"
FIELD_ACCEPTED_EFFECT = "accepted_effect"
FIELD_OPTIONS = "options"
FIELD_REASON = "reason"

DEFAULT_NAME = "Nibbler"
DEFAULT_SESSION_TTL = 60
DEFAULT_MAX_CHOICES = 3
DEFAULT_SCRIPT_RESOLVE = "script.nibbler_light_effect_resolve"
DEFAULT_SCRIPT_DISCOVERY = "script.nibbler_light_effect_discovery"
DEFAULT_SCRIPT_APPLY = "script.nibbler_light_effect_apply"
DEFAULT_SCRIPT_APPLY_ONE = "script.nibbler_light_effect_apply_one"

SCRIPT_KEYS: tuple[tuple[str, str], ...] = (
    ("resolve", CONF_SCRIPT_RESOLVE),
    ("discovery", CONF_SCRIPT_DISCOVERY),
    ("apply", CONF_SCRIPT_APPLY),
    ("apply_one", CONF_SCRIPT_APPLY_ONE),
)

HANDOFF_KINDS = ("command", "discovery", "clarification", "refusal")
ORIGIN_KINDS = ("satellite", "user", "device", "anonymous")
