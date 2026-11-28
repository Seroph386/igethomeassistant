"""Home Assistant action for acknowledged structured outcome ingestion."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
import voluptuous as vol

from .const import (
    CONF_CONFIG_ENTRY_ID,
    DOMAIN,
    FIELD_ACCEPTED_EFFECT,
    FIELD_CONVERSATION_ID,
    FIELD_KIND,
    FIELD_OPTIONS,
    FIELD_ORIGIN_ID,
    FIELD_ORIGIN_KIND,
    FIELD_OUTCOME_ID,
    FIELD_PROMPT_TEXT,
    FIELD_REASON,
    FIELD_TARGET,
    HANDOFF_KINDS,
    ORIGIN_KINDS,
    SERVICE_RECORD_OUTCOME,
)

def _text(max_length: int) -> vol.All:
    return vol.All(str, vol.Length(min=1, max=max_length))


_TARGET_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): _text(255),
        vol.Required("friendly_name"): _text(255),
        vol.Required("source"): vol.In(("explicit", "satellite", "configured", "handoff", "stage4j")),
        vol.Required("original_text"): _text(255),
        vol.Optional("accepted_at"): _text(64),
    },
    extra=vol.PREVENT_EXTRA,
)

_EFFECT_SCHEMA = vol.Schema(
    {
        vol.Required("requested_text"): _text(255),
        vol.Required("resolved_effect"): _text(255),
        vol.Required("match_type"): _text(64),
        vol.Optional("accepted_at"): _text(64),
    },
    extra=vol.PREVENT_EXTRA,
)

_CHOICE_SCHEMA = vol.Schema(
    {
        vol.Required("index"): vol.All(vol.Coerce(int), vol.Range(min=1, max=20)),
        vol.Required("label"): _text(255),
        vol.Required("effect_key"): _text(255),
    },
    extra=vol.PREVENT_EXTRA,
)

RECORD_OUTCOME_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_CONFIG_ENTRY_ID): _text(255),
        vol.Required(FIELD_OUTCOME_ID): _text(255),
        vol.Required(FIELD_CONVERSATION_ID): _text(255),
        vol.Required(FIELD_ORIGIN_KIND): vol.In(ORIGIN_KINDS),
        vol.Optional(FIELD_ORIGIN_ID): vol.Any(None, _text(255)),
        vol.Required(FIELD_KIND): vol.In(HANDOFF_KINDS),
        vol.Required(FIELD_PROMPT_TEXT): _text(1000),
        vol.Optional(FIELD_TARGET): vol.Any(None, _TARGET_SCHEMA),
        vol.Optional(FIELD_ACCEPTED_EFFECT): vol.Any(None, _EFFECT_SCHEMA),
        vol.Optional(FIELD_OPTIONS, default=[]): [_CHOICE_SCHEMA],
        vol.Optional(FIELD_REASON, default=""): vol.All(str, vol.Length(max=500)),
    },
    extra=vol.PREVENT_EXTRA,
)


async def async_record_outcome(
    hass: HomeAssistant, data: Mapping[str, Any], context: Any = None
) -> dict[str, Any]:
    """No service caller is an attested outcome producer in this foundation.

    Even a matching authenticated user is not proof of a script result.
    Only trusted in-process code can write the entry's OutcomeStore.
    """
    raise ServiceValidationError("No verified outcome producer is installed")


async def _async_handle_record_outcome(call: ServiceCall) -> dict[str, Any]:
    return await async_record_outcome(call.hass, call.data, call.context)


@callback
def async_register_record_outcome(hass: HomeAssistant) -> None:
    """Register the action once at integration setup."""

    hass.services.async_register(
        DOMAIN,
        SERVICE_RECORD_OUTCOME,
        _async_handle_record_outcome,
        schema=RECORD_OUTCOME_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
