"""Runtime adapters binding the portable core to Home Assistant APIs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import (
    CONF_EFFECTS,
    CONF_EFFECT_METADATA_JSON,
    CONF_KNOWN_TARGETS,
    CONF_MAX_CHOICES,
    CONF_MOCK_OLLAMA,
    CONF_OLLAMA_BASE_URL,
    CONF_OLLAMA_KEEP_ALIVE,
    CONF_OLLAMA_MODEL,
    CONF_OLLAMA_NUM_CTX,
    CONF_OLLAMA_NUM_PREDICT,
    CONF_OLLAMA_TEMPERATURE,
    CONF_SESSION_TTL,
    CONF_SCRIPT_APPLY,
    CONF_SCRIPT_APPLY_ONE,
    CONF_SCRIPT_DISCOVERY,
    CONF_SCRIPT_RESOLVE,
)
from .core.capabilities.metadata import EffectMetadataStore
from .core.models import (
    AuthorizationBoundary,
    ScriptResponse,
    TargetContext,
)
from .core.ollama_client import FakeOllamaClient
from .core.router import Router, RouterConfig
from .outcomes import OutcomeStore
from .schemas import authorization_boundary

class HAConfiguredServiceGateway:
    """Hard interlock: this stage has no path to HA's service dispatcher."""

    @property
    def services(self) -> HAConfiguredServiceGateway:
        return self

    async def async_call(
        self,
        domain: str,
        service: str,
        *,
        target: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> ScriptResponse:
        return ScriptResponse(status="unavailable", message="Device actions are disabled")


def _ha_live_effects(
    hass: HomeAssistant,
) -> Callable[[str], tuple[str, ...] | None]:
    """Return a read-only provider for the live HA ``effect_list`` attribute."""

    def provider(entity_id: str) -> tuple[str, ...] | None:
        states = getattr(hass, "states", None)
        if states is None:
            return None
        state = states.get(entity_id)
        if state is None or getattr(state, "state", None) not in ("on", "off"):
            return None
        values = getattr(state, "attributes", {}).get("effect_list")
        if not isinstance(values, (list, tuple)) or not all(isinstance(v, str) and v.strip() for v in values):
            return None
        return tuple(str(value) for value in values)

    return provider


def _device_model(hass: HomeAssistant, entity_id: str) -> str | None:
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None or entity.device_id is None:
        return None
    device = dr.async_get(hass).async_get(entity.device_id)
    return (device.model_id or device.model) if device else None


def _scripts(settings: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    scripts: dict[str, tuple[str, str]] = {}
    for key, entity_id in (
        ("resolve", settings[CONF_SCRIPT_RESOLVE]),
        ("discovery", settings[CONF_SCRIPT_DISCOVERY]),
        ("apply", settings[CONF_SCRIPT_APPLY]),
        ("apply_one", settings[CONF_SCRIPT_APPLY_ONE]),
    ):
        domain, service = str(entity_id).split(".", 1)
        scripts[key] = (domain, service)
    return scripts


class NibblerRuntime:
    """One config entry's router, sessions, outcomes and HA adapters."""

    def __init__(
        self, hass: HomeAssistant, settings: Mapping[str, Any]
    ) -> None:
        self.settings = dict(settings)
        self.gateway = HAConfiguredServiceGateway()
        self.outcomes = OutcomeStore(int(self.settings[CONF_SESSION_TTL]))

        boundary: AuthorizationBoundary = authorization_boundary(self.settings)
        targets = {
            label: TargetContext.from_dict(target)
            for label, target in self.settings[CONF_KNOWN_TARGETS].items()
        }
        config = RouterConfig(
            configured_authorization=boundary,
            script_enforced_authorization=None,  # No independent script-policy/label verifier.
            known_targets=targets,
            effects=tuple(str(effect) for effect in self.settings[CONF_EFFECTS]),
            scripts=_scripts(self.settings),
            max_choices=int(self.settings[CONF_MAX_CHOICES]),
            session_ttl=int(self.settings[CONF_SESSION_TTL]),
            discovery_from_config=True,
            resolve_from_config=True,
            apply_disabled=True,
            read_handoff_on_direct=True,
            effect_metadata=EffectMetadataStore.from_dicts(
                self.settings.get(CONF_EFFECT_METADATA_JSON, "[]")
            ),
            model_provider=lambda entity_id: _device_model(hass, entity_id),
            live_effect_provider=_ha_live_effects(hass),
            ollama_model=str(self.settings[CONF_OLLAMA_MODEL]),
            ollama_responses=[],
            ollama_num_ctx=self.settings.get(CONF_OLLAMA_NUM_CTX),
            ollama_temperature=self.settings.get(CONF_OLLAMA_TEMPERATURE),
            ollama_num_predict=self.settings.get(CONF_OLLAMA_NUM_PREDICT),
            ollama_keep_alive=self.settings.get(CONF_OLLAMA_KEEP_ALIVE),
        )
        self.ollama = FakeOllamaClient(
            model=config.ollama_model,
            responses=config.ollama_responses,
            options=config.ollama_options(),
            keep_alive=config.ollama_keep_alive,
            history_limit=0,
        )
        self.router = Router(
            hass=self.gateway,
            config=config,
            handoff_transports=[self.outcomes],
            ollama=self.ollama,
            session_store=None,
        )

    @property
    def mock_ollama(self) -> bool:
        return bool(self.settings.get(CONF_MOCK_OLLAMA, True))

    @property
    def ollama_base_url(self) -> str:
        """Return the configured endpoint without ever using it in this stage."""

        return str(self.settings.get(CONF_OLLAMA_BASE_URL, ""))
