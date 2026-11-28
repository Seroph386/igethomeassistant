"""Selectable, tool-free Nibbler conversation entity."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from homeassistant.components.conversation.const import ConversationEntityFeature
from homeassistant.components.conversation.entity import ConversationEntity
from homeassistant.components.conversation.models import ConversationInput, ConversationResult
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.helpers.intent import IntentResponse

from .const import CONF_NAME, DOMAIN
from .core.models import Origin, TurnInput
from .schemas import effective_settings

def _origin_for(user_input: ConversationInput) -> Origin:
    user_id = getattr(user_input.context, "user_id", None)
    # A shared voice appliance's HA account authenticates the client, not
    # the speaker. The device/satellite remains separate on TurnInput.
    if user_id and not (user_input.satellite_id or user_input.device_id):
        return Origin(kind="user", id=str(user_id))
    return Origin(kind="anonymous")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: entity_platform.AddEntitiesCallback,
) -> None:
    """Add one selectable conversation agent for this config entry."""

    settings = effective_settings(entry.data, entry.options)
    async_add_entities([NibblerConversationEntity(hass, entry, settings)])


class NibblerConversationEntity(ConversationEntity):
    """Route a turn deterministically without exposing LLM device tools."""

    _attr_should_poll = False
    _attr_supported_features = ConversationEntityFeature(0)
    _attr_icon = "mdi:brain"

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, settings: dict[str, Any]
    ) -> None:
        self.hass = hass
        self._entry = entry
        self._settings = settings
        self._attr_name = str(settings[CONF_NAME])
        self._attr_unique_id = f"{entry.entry_id}_conversation"

    @property
    def supported_languages(self) -> list[str]:
        """Return the languages handled by the portable core."""

        return ["en"]

    async def async_process(self, user_input: ConversationInput) -> ConversationResult:
        """Process one agent-owned turn through the shared router."""

        from .runtime import NibblerRuntime

        runtime: NibblerRuntime = self.hass.data[DOMAIN][self._entry.entry_id]
        conversation_id = user_input.conversation_id or f"nibbler-{uuid4().hex}"
        turn = TurnInput(
            text=user_input.text,
            conversation_id=conversation_id,
            origin=_origin_for(user_input),
            language=user_input.language,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            context_user_id=getattr(user_input.context, "user_id", None),
            invocation="unknown",  # ConversationInput exposes neither source nor ownership.
            agent_owned_continuation=False,
        )
        decision = await runtime.router.handle(turn)
        speech = decision.speech
        response = IntentResponse(language=user_input.language)
        response.async_set_speech(speech)
        return ConversationResult(
            response=response,
            conversation_id=conversation_id,
            continue_conversation=decision.continue_conversation,
        )
