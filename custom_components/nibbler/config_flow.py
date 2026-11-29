"""UI config flow for the Nibbler integration foundation."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.core import callback
import voluptuous as vol

from .const import (
    CONF_ALLOWLIST,
    CONF_AUTHORIZATION_SOURCE,
    CONF_AUTHORIZED_ENTITY_IDS,
    CONF_DEVICE_MODEL,
    CONF_EFFECTS,
    CONF_EFFECT_METADATA_JSON,
    CONF_KNOWN_TARGETS_JSON,
    CONF_MAX_CHOICES,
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
    DOMAIN,
)
from .core.response_policy import RESPONSE_MODES
from .schemas import normalize_settings

_TEXT = vol.All(str, vol.Length(min=1, max=255))
_CSV = vol.All(str, vol.Length(min=1, max=4096))
_JSON = vol.All(str, vol.Length(max=16384))
_OPTIONAL_TEXT = vol.All(str, vol.Length(max=80))


def _config_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_NAME, default=DEFAULT_NAME): _TEXT,
            vol.Required(CONF_OLLAMA_BASE_URL): _TEXT,
            vol.Required(CONF_OLLAMA_MODEL): _TEXT,
            vol.Required(CONF_AUTHORIZATION_SOURCE): _TEXT,
            vol.Required(CONF_AUTHORIZED_ENTITY_IDS): _CSV,
            vol.Optional(CONF_ALLOWLIST, default=""): str,
            vol.Optional(CONF_KNOWN_TARGETS_JSON, default="{}"): _JSON,
            vol.Optional(CONF_EFFECTS): _CSV,
            vol.Optional(CONF_EFFECT_METADATA_JSON, default="[]"): _JSON,
            vol.Optional(CONF_DEVICE_MODEL, default=""): _OPTIONAL_TEXT,
            vol.Optional(CONF_SCRIPT_RESOLVE, default=DEFAULT_SCRIPT_RESOLVE): _TEXT,
            vol.Optional(CONF_SCRIPT_DISCOVERY, default=DEFAULT_SCRIPT_DISCOVERY): _TEXT,
            vol.Optional(CONF_SCRIPT_APPLY, default=DEFAULT_SCRIPT_APPLY): _TEXT,
            vol.Optional(CONF_SCRIPT_APPLY_ONE, default=DEFAULT_SCRIPT_APPLY_ONE): _TEXT,
            vol.Optional(CONF_SESSION_TTL, default=DEFAULT_SESSION_TTL): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=300)
            ),
            vol.Optional(CONF_MAX_CHOICES, default=DEFAULT_MAX_CHOICES): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=10)
            ),
            vol.Optional(CONF_OLLAMA_NUM_CTX): vol.All(
                vol.Coerce(int), vol.Range(min=512, max=131072)
            ),
            vol.Optional(CONF_OLLAMA_TEMPERATURE): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=2.0)
            ),
            vol.Optional(CONF_OLLAMA_NUM_PREDICT): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=4096)
            ),
            vol.Optional(CONF_OLLAMA_KEEP_ALIVE): str,
            vol.Optional(CONF_RESPONSE_MODE, default=DEFAULT_RESPONSE_MODE): vol.In(
                RESPONSE_MODES
            ),
        },
        extra=vol.PREVENT_EXTRA,
    )


class NibblerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create one Nibbler config entry; no network verification is performed."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect connection-independent configuration."""

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                data = normalize_settings(user_input)
            except (TypeError, ValueError):
                errors["base"] = "invalid_settings"
            else:
                await self.async_set_unique_id(data[CONF_NAME].strip().lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=data[CONF_NAME], data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=_config_schema(),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> Any:
        """Return the options flow for this entry."""

        from .options_flow import NibblerOptionsFlow

        return NibblerOptionsFlow()
