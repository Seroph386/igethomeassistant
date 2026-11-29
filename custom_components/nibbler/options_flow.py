"""Options flow for mutable Nibbler settings."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
import voluptuous as vol

from .const import (
    CONF_ALLOWLIST,
    CONF_DEVICE_MODEL,
    CONF_EFFECTS,
    CONF_EFFECT_METADATA_JSON,
    CONF_KNOWN_TARGETS_JSON,
    CONF_MAX_CHOICES,
    CONF_NAME,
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
    DEFAULT_RESPONSE_MODE,
)
from .core.response_policy import RESPONSE_MODES
from .schemas import OPTION_FIELDS, effective_settings, option_suggestions

_TEXT = vol.All(str, vol.Length(min=1, max=255))
_CSV = vol.All(str, vol.Length(min=1, max=4096))
_JSON = vol.All(str, vol.Length(max=16384))
_OPTIONAL_TEXT = vol.All(str, vol.Length(max=80))
_INT_1_300 = vol.All(vol.Coerce(int), vol.Range(min=1, max=300))
_INT_1_10 = vol.All(vol.Coerce(int), vol.Range(min=1, max=10))
_INT_CTX = vol.All(vol.Coerce(int), vol.Range(min=512, max=131072))
_INT_PREDICT = vol.All(vol.Coerce(int), vol.Range(min=1, max=4096))
_FLOAT_TEMP = vol.All(vol.Coerce(float), vol.Range(min=0.0, max=2.0))


def _optional(marker: Any, validator: Any, values: dict[str, Any]) -> tuple[Any, Any]:
    """Return a marker with a default only when a stored value exists."""

    key = marker.schema
    if key in values:
        return vol.Optional(key, default=values[key]), validator
    return vol.Optional(key), validator


def _options_schema(values: dict[str, Any]) -> vol.Schema:
    schema: dict[Any, Any] = {
        vol.Required(CONF_NAME, default=values.get(CONF_NAME, "Nibbler")): _TEXT,
        vol.Required(CONF_ALLOWLIST, default=""): str,
        vol.Required(CONF_KNOWN_TARGETS_JSON, default="{}"): _JSON,
        vol.Required(CONF_EFFECTS): _CSV,
        vol.Required(
            CONF_EFFECT_METADATA_JSON,
            default=values.get(CONF_EFFECT_METADATA_JSON, "[]"),
        ): _JSON,
        vol.Required(
            CONF_DEVICE_MODEL, default=values.get(CONF_DEVICE_MODEL, "")
        ): _OPTIONAL_TEXT,
        vol.Required(CONF_SCRIPT_RESOLVE, default=values[CONF_SCRIPT_RESOLVE]): _TEXT,
        vol.Required(CONF_SCRIPT_DISCOVERY, default=values[CONF_SCRIPT_DISCOVERY]): _TEXT,
        vol.Required(CONF_SCRIPT_APPLY, default=values[CONF_SCRIPT_APPLY]): _TEXT,
        vol.Required(CONF_SCRIPT_APPLY_ONE, default=values[CONF_SCRIPT_APPLY_ONE]): _TEXT,
        vol.Required(
            CONF_SESSION_TTL, default=values.get(CONF_SESSION_TTL, 60)
        ): _INT_1_300,
        vol.Required(
            CONF_MAX_CHOICES, default=values.get(CONF_MAX_CHOICES, 3)
        ): _INT_1_10,
        vol.Required(
            CONF_RESPONSE_MODE,
            default=values.get(CONF_RESPONSE_MODE, DEFAULT_RESPONSE_MODE),
        ): vol.In(RESPONSE_MODES),
    }
    for marker, validator in (
        _optional(vol.Optional(CONF_OLLAMA_MODEL), _TEXT, values),
        _optional(vol.Optional(CONF_OLLAMA_NUM_CTX), _INT_CTX, values),
        _optional(vol.Optional(CONF_OLLAMA_TEMPERATURE), _FLOAT_TEMP, values),
        _optional(vol.Optional(CONF_OLLAMA_NUM_PREDICT), _INT_PREDICT, values),
        _optional(vol.Optional(CONF_OLLAMA_KEEP_ALIVE), str, values),
    ):
        schema[marker] = validator
    return vol.Schema(schema, extra=vol.PREVENT_EXTRA)


class NibblerOptionsFlow(OptionsFlow):
    """Edit mutable settings without changing the authorization boundary."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the options form."""

        entry = self.config_entry
        suggestions = option_suggestions(entry.data, entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = effective_settings(entry.data, user_input)
            except (TypeError, ValueError):
                errors["base"] = "invalid_settings"
            else:
                options = {
                    key: settings[key] for key in OPTION_FIELDS if key in settings
                }
                return self.async_create_entry(title="", data=options)

        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(suggestions),
            errors=errors,
        )
