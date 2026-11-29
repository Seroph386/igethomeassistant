"""Real Home Assistant 2026.11.3 API compatibility checks.

These tests are skipped when Home Assistant is not importable. They import the
real HA classes rather than stubs; all I/O stays in memory and no device,
network or production Home Assistant state is touched.
"""

from __future__ import annotations

import json
import importlib.util
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock, patch

try:
    from homeassistant.components.conversation.const import ConversationEntityFeature
    from homeassistant.components.conversation.entity import ConversationEntity
    from homeassistant.components.conversation.models import (
        ConversationInput,
        ConversationResult,
    )
    from homeassistant.config_entries import ConfigFlow, OptionsFlow
    from homeassistant.core import Context, SupportsResponse
    from homeassistant.data_entry_flow import AbortFlow, FlowResultType
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers.intent import IntentResponse

    from custom_components.nibbler import async_setup
    from custom_components.nibbler.config_flow import NibblerConfigFlow, _config_schema
    from custom_components.nibbler.const import (
        CONF_ALLOWLIST,
        CONF_AUTHORIZATION_SOURCE,
        CONF_AUTHORIZED_ENTITY_IDS,
        CONF_DEVICE_MODEL,
        CONF_EFFECT_METADATA_JSON,
        CONF_EFFECTS,
        CONF_KNOWN_TARGETS_JSON,
        CONF_MAX_CHOICES,
        CONF_NAME,
        CONF_OLLAMA_BASE_URL,
        CONF_OLLAMA_MODEL,
        CONF_RESPONSE_MODE,
        CONF_SCRIPT_APPLY,
        CONF_SCRIPT_APPLY_ONE,
        CONF_SCRIPT_DISCOVERY,
        CONF_SCRIPT_RESOLVE,
        CONF_SESSION_TTL,
        DOMAIN,
        SERVICE_RECORD_OUTCOME,
    )
    from custom_components.nibbler.conversation import NibblerConversationEntity
    from custom_components.nibbler.options_flow import NibblerOptionsFlow, _options_schema
    from custom_components.nibbler.runtime import NibblerRuntime
    from custom_components.nibbler.schemas import normalize_settings, option_suggestions
    from custom_components.nibbler.service import RECORD_OUTCOME_SCHEMA, async_record_outcome

    HAS_HOME_ASSISTANT = True
except ImportError:
    if importlib.util.find_spec("homeassistant") is not None:
        raise
    HAS_HOME_ASSISTANT = False

REPO_ROOT = Path(__file__).parents[1]


class _Services:
    def __init__(self) -> None:
        self.calls: list[object] = []
        self.registrations: list[tuple[str, str, object]] = []

    def has_service(self, domain: str, service: str) -> bool:
        return any(item[0] == domain and item[1] == service for item in self.registrations)

    def async_register(self, domain, service, handler, schema=None, supports_response=None):
        self.registrations.append((domain, service, supports_response))


class _State:
    state = "off"
    def __init__(self, attributes: dict[str, object]) -> None:
        self.attributes = attributes


class _States:
    def __init__(self, states: dict[str, _State] | None = None) -> None:
        self._states = states or {}

    def get(self, entity_id: str) -> _State | None:
        return self._states.get(entity_id)


class _Hass:
    def __init__(self, states: dict[str, _State] | None = None) -> None:
        self.data: dict[str, object] = {}
        self.services = _Services()
        self.states = _States(states)


class _Entry:
    def __init__(self, entry_id: str, data: dict[str, object]) -> None:
        self.entry_id = entry_id
        self.data = data
        self.options: dict[str, object] = {}


@unittest.skipUnless(HAS_HOME_ASSISTANT, "Home Assistant is not installed in this interpreter")
class HARealApiCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    def _settings(self) -> dict[str, object]:
        return normalize_settings(
            {
                CONF_NAME: "Test Agent",
                "ollama_base_url": "http://inference.invalid",
                "ollama_model": "test-model",
                "authorization_source": "label:test-label",
                "authorized_entity_ids": "light.test_light",
                "known_targets_json": (
                    '{"Test Light": {"entity_id": "light.test_light", '
                    '"friendly_name": "Test Light", "source": "configured", '
                    '"original_text": "Test Light"}}'
                ),
                "effects": "warm, cool",
            }
        )

    def test_manifest_declares_config_flow_and_conversation_dependency(self) -> None:
        manifest = json.loads(
            (REPO_ROOT / "custom_components" / "nibbler" / "manifest.json").read_text()
        )
        self.assertEqual(manifest["domain"], DOMAIN)
        self.assertTrue(manifest["config_flow"])
        self.assertIn("conversation", manifest["dependencies"])

    def test_real_flow_and_entity_base_classes(self) -> None:
        self.assertTrue(issubclass(NibblerConfigFlow, ConfigFlow))
        self.assertTrue(issubclass(NibblerOptionsFlow, OptionsFlow))
        self.assertTrue(issubclass(NibblerConversationEntity, ConversationEntity))
        entity = NibblerConversationEntity(_Hass(), _Entry("entry-test", self._settings()), self._settings())
        self.assertEqual(entity.supported_features, ConversationEntityFeature(0))

    def test_service_schema_and_registration_use_real_ha_contracts(self) -> None:
        payload = RECORD_OUTCOME_SCHEMA(
            {
                "outcome_id": "outcome-api",
                "conversation_id": "conversation-test",
                "origin_kind": "user",
                "origin_id": "caller-test",
                "kind": "discovery",
                "prompt_text": "Available effects:",
                "target": {
                    "entity_id": "light.test_light",
                    "friendly_name": "Test Light",
                    "source": "configured",
                    "original_text": "Test Light",
                },
                "options": [{"index": 1, "label": "warm", "effect_key": "warm"}],
            }
        )
        self.assertEqual(payload["outcome_id"], "outcome-api")
        self.assertEqual(payload["options"], [{"index": 1, "label": "warm", "effect_key": "warm"}])

    def test_flow_schemas_validate_real_form_values(self) -> None:
        config_payload = _config_schema()(
            {
                "name": "Test Agent",
                "ollama_base_url": "http://inference.invalid",
                "ollama_model": "test-model",
                "authorization_source": "label:test-label",
                "authorized_entity_ids": "light.test_light",
                "effects": "warm, cool",
                "known_targets_json": (
                    '{"Test Light": {"entity_id": "light.test_light", '
                    '"friendly_name": "Test Light", "source": "configured", '
                    '"original_text": "Test Light"}}'
                ),
            }
        )
        self.assertEqual(config_payload["effects"], "warm, cool")

        stored = self._settings()
        options_payload = _options_schema(option_suggestions(stored))(
            {
                "name": "Test Agent",
                "allowlist": "",
                "known_targets_json": option_suggestions(stored)["known_targets_json"],
                "effects": "warm, cool, pulse",
                "script_resolve": "script.nibbler_light_effect_resolve",
                "script_discovery": "script.nibbler_light_effect_discovery",
                "script_apply": "script.nibbler_light_effect_apply",
                "script_apply_one": "script.nibbler_light_effect_apply_one",
                "session_ttl": 60,
                "max_choices": 3,
            }
        )
        self.assertEqual(options_payload["effects"], "warm, cool, pulse")
        with self.assertRaises(Exception):
            _config_schema()({**config_payload, "unexpected": "value"})

    async def test_config_flow_unique_id_abort_and_create(self) -> None:
        payload = _config_schema()(
            {
                CONF_NAME: "Test Agent",
                CONF_OLLAMA_BASE_URL: "http://inference.invalid",
                CONF_OLLAMA_MODEL: "test-model",
                CONF_AUTHORIZATION_SOURCE: "label:test-label",
                CONF_AUTHORIZED_ENTITY_IDS: "light.test_light",
                CONF_EFFECTS: "warm, cool",
            }
        )
        flow = NibblerConfigFlow()
        flow.hass = _Hass()
        flow.hass.config_entries = Mock()
        flow.context = {"source": "user"}
        flow.handler = DOMAIN
        flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = SimpleNamespace(
            source="user", state=None
        )

        with patch.object(flow, "_async_in_progress", return_value=[]):
            with self.assertRaises(AbortFlow) as raised:
                await flow.async_step_user(payload)
        self.assertEqual(raised.exception.reason, "already_configured")
        flow.hass.config_entries.async_entry_for_domain_unique_id.assert_any_call(
            DOMAIN, "test agent"
        )

        flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None
        with patch.object(flow, "_async_in_progress", return_value=[]):
            result = await flow.async_step_user(payload)
        self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(result["title"], "Test Agent")
        self.assertEqual(result["data"], normalize_settings(payload))

    async def test_options_flow_step_applies_edits(self) -> None:
        stored = self._settings()
        suggestions = option_suggestions(stored)
        payload = _options_schema(suggestions)(
            {
                CONF_NAME: "Test Agent",
                CONF_ALLOWLIST: "",
                CONF_KNOWN_TARGETS_JSON: suggestions[CONF_KNOWN_TARGETS_JSON],
                CONF_EFFECTS: "warm, cool, pulse",
                CONF_EFFECT_METADATA_JSON: "[]",
                CONF_DEVICE_MODEL: "",
                CONF_SCRIPT_RESOLVE: stored[CONF_SCRIPT_RESOLVE],
                CONF_SCRIPT_DISCOVERY: stored[CONF_SCRIPT_DISCOVERY],
                CONF_SCRIPT_APPLY: stored[CONF_SCRIPT_APPLY],
                CONF_SCRIPT_APPLY_ONE: stored[CONF_SCRIPT_APPLY_ONE],
                CONF_SESSION_TTL: 60,
                CONF_MAX_CHOICES: 3,
                CONF_RESPONSE_MODE: "silent_same_area_observable_success",
            }
        )
        flow = NibblerOptionsFlow()
        flow.hass = _Hass()
        flow.hass.config_entries = Mock()
        flow.hass.config_entries.async_get_known_entry.return_value = _Entry(
            "entry-options", stored
        )
        flow.handler = "entry-options"
        result = await flow.async_step_init(payload)
        flow.hass.config_entries.async_get_known_entry.assert_called_once_with("entry-options")

        self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(result["data"][CONF_EFFECTS], ["warm", "cool", "pulse"])
        self.assertEqual(
            result["data"][CONF_RESPONSE_MODE], "silent_same_area_observable_success"
        )
        self.assertNotIn(CONF_AUTHORIZATION_SOURCE, result["data"])

    async def test_async_setup_registers_action_once(self) -> None:
        hass = _Hass()
        self.assertTrue(await async_setup(hass, {}))
        self.assertEqual(len(hass.services.registrations), 1)
        self.assertEqual(hass.services.registrations[0][:2], (DOMAIN, SERVICE_RECORD_OUTCOME))
        self.assertEqual(hass.services.registrations[0][2], SupportsResponse.OPTIONAL)
        await async_setup(hass, {})
        self.assertEqual(len(hass.services.registrations), 1)

    async def test_runtime_uses_mocked_classification_and_disabled_apply(self) -> None:
        hass = _Hass()
        runtime = NibblerRuntime(hass, self._settings())
        self.assertTrue(runtime.mock_ollama)
        self.assertTrue(runtime.router.config.apply_disabled)
        self.assertTrue(runtime.router.config.discovery_from_config)
        self.assertTrue(runtime.router.config.resolve_from_config)
        self.assertTrue(runtime.router.config.read_handoff_on_direct)
        self.assertEqual(runtime.ollama.responses, [])

    async def test_conversation_entity_processes_with_real_conversation_result(self) -> None:
        hass = _Hass()
        settings = self._settings()
        entry = _Entry("entry-test", settings)
        runtime = NibblerRuntime(hass, settings)
        hass.data[DOMAIN] = {entry.entry_id: runtime}
        entity = NibblerConversationEntity(hass, entry, settings)

        user_input = ConversationInput(
            text="What lighting effects are available for Test Light?",
            context=Context(user_id="caller-test"),
            conversation_id="conversation-test",
            device_id=None,
            satellite_id=None,
            language="en",
            agent_id="conversation.test",
        )
        result = await entity.async_process(user_input)
        self.assertIsInstance(result, ConversationResult)
        self.assertIsInstance(result.response, IntentResponse)
        speech = result.response.speech["plain"]["speech"]
        self.assertIn("warm", speech)
        self.assertFalse(hass.services.calls)

    async def test_runtime_uses_live_effect_list_when_available(self) -> None:
        hass = _Hass(
            {"light.test_light": _State({"effect_list": ["warm", "pulse"]})}
        )
        settings = self._settings()
        entry = _Entry("entry-test", settings)
        runtime = NibblerRuntime(hass, settings)
        hass.data[DOMAIN] = {entry.entry_id: runtime}
        entity = NibblerConversationEntity(hass, entry, settings)

        user_input = ConversationInput(
            text="What lighting effects are available for Test Light?",
            context=Context(user_id="caller-test"),
            conversation_id="conversation-live",
            device_id=None,
            satellite_id=None,
            language="en",
            agent_id="conversation.test",
        )
        result = await entity.async_process(user_input)
        speech = result.response.speech["plain"]["speech"]
        self.assertIn("warm", speech)
        self.assertIn("pulse", speech)
        self.assertNotIn("cool", speech)
        self.assertFalse(hass.services.calls)

    async def test_record_outcome_rejects_unverified_callers(self) -> None:
        hass = _Hass()
        settings = self._settings()
        runtime = NibblerRuntime(hass, settings)
        hass.data[DOMAIN] = {"entry-test": runtime}
        payload = RECORD_OUTCOME_SCHEMA(
            {
                "config_entry_id": "entry-test",
                "outcome_id": "outcome-caller",
                "conversation_id": "conversation-test",
                "origin_kind": "user",
                "origin_id": "caller-other",
                "kind": "discovery",
                "prompt_text": "Available effects:",
                "target": {
                    "entity_id": "light.test_light",
                    "friendly_name": "Test Light",
                    "source": "configured",
                    "original_text": "Test Light",
                },
                "options": [{"index": 1, "label": "warm", "effect_key": "warm"}],
            }
        )
        with self.assertRaises(ServiceValidationError):
            await async_record_outcome(hass, payload, Context(user_id="caller-test"))

        payload["origin_id"] = "caller-test"
        for context in (Context(user_id="caller-test"), Context(), None):
            with self.assertRaises(ServiceValidationError):
                await async_record_outcome(hass, payload, context)
        self.assertEqual(await runtime.outcomes.snapshot(), ())

    async def test_recorded_outcome_is_consumed_without_apply(self) -> None:
        hass = _Hass()
        settings = self._settings()
        entry = _Entry("entry-test", settings)
        runtime = NibblerRuntime(hass, settings)
        hass.data[DOMAIN] = {entry.entry_id: runtime}
        entity = NibblerConversationEntity(hass, entry, settings)

        ack = await runtime.outcomes.record(
            RECORD_OUTCOME_SCHEMA(
                {
                    "outcome_id": "outcome-api-followup",
                    "conversation_id": "conversation-test",
                    "origin_kind": "user",
                    "origin_id": "caller-test",
                    "kind": "discovery",
                    "prompt_text": "Available effects:",
                    "target": {
                        "entity_id": "light.test_light",
                        "friendly_name": "Test Light",
                        "source": "configured",
                        "original_text": "Test Light",
                    },
                    "options": [{"index": 1, "label": "warm", "effect_key": "warm"}],
                }
            )
        )
        self.assertEqual(ack["status"], "accepted")

        user_input = ConversationInput(
            text="the first one",
            context=Context(user_id="caller-test"),
            conversation_id="conversation-test",
            device_id=None,
            satellite_id=None,
            language="en",
            agent_id="conversation.test",
        )
        result = await entity.async_process(user_input)
        speech = result.response.speech["plain"]["speech"]
        self.assertIn("disabled", speech)
        self.assertFalse(hass.services.calls)

    async def test_ha_invocation_and_speaker_evidence(self) -> None:
        hass = _Hass()
        entry = _Entry("entry-test", self._settings())
        runtime = NibblerRuntime(hass, entry.data)
        hass.data[DOMAIN] = {entry.entry_id: runtime}
        entity = NibblerConversationEntity(hass, entry, entry.data)
        runtime.router.handle = AsyncMock(wraps=runtime.router.handle)
        for device, satellite, user, kind in [
            (None, None, "test-user", "user"), (None, "sat-test", None, "anonymous"),
            ("device-test", "sat-test", "client-account", "anonymous"),
        ]:
            result = await entity.async_process(ConversationInput(
                text="Turn off the first light", context=Context(user_id=user),
                conversation_id="same-id", device_id=device, satellite_id=satellite,
                language="en", agent_id="conversation.test"))
            turn = runtime.router.handle.await_args.args[0]
            self.assertEqual((turn.invocation, turn.agent_owned_continuation), ("unknown", False))
            self.assertEqual((turn.origin.kind, turn.device_id, turn.satellite_id), (kind, device, satellite))
            self.assertIn("normal assistant pipeline", result.response.speech["plain"]["speech"])
        self.assertFalse(hass.services.calls)

    async def test_model_and_live_state_are_per_device(self) -> None:
        from custom_components.nibbler import runtime as adapters

        a, b = "light.test_light", "light.test_other"
        on, offline = _State({"effect_list": []}), _State({"effect_list": ["stale"]})
        offline.state = "unavailable"
        runtime = NibblerRuntime(_Hass({a: on, b: offline}), self._settings())
        ctx = runtime.router.context
        self.assertEqual(ctx.live_effect_provider(a), ())
        self.assertIsNone(ctx.live_effect_provider(b))
        self.assertIsNone(ctx.live_effect_provider("light.test_missing"))
        entities = {a: SimpleNamespace(device_id="a"), b: SimpleNamespace(device_id="b")}
        devices = {"a": SimpleNamespace(model_id="MODEL-A", model=None),
                   "b": SimpleNamespace(model_id="MODEL-B", model=None)}
        with patch.object(adapters.er, "async_get", return_value=SimpleNamespace(async_get=entities.get)), \
             patch.object(adapters.dr, "async_get", return_value=SimpleNamespace(async_get=devices.get)):
            self.assertEqual([ctx.model_for(i) for i in [a, b, "light.test_missing"]], ["MODEL-A", "MODEL-B", None])

    async def test_runtime_interlocks_and_histories(self) -> None:
        hass = _Hass()
        runtime = NibblerRuntime(hass, {**self._settings(), "apply_disabled": False})
        self.assertTrue(runtime.router.config.apply_disabled)
        self.assertFalse(runtime.router.context.authorization_check().compatible)
        self.assertIsNone(runtime.router.context.script_enforced_authorization)
        for _ in range(40):
            denied = await runtime.gateway.async_call("script", "test_apply")
            self.assertEqual(denied.status, "unavailable")
            await runtime.ollama.classify(runtime.ollama.build_request(system="test", user="test"))
        self.assertEqual(runtime.ollama.recorded(), ())
        self.assertFalse(hass.services.calls)

    async def test_entry_lifecycle_and_entity_agent_lookup(self) -> None:
        from homeassistant.components.conversation.agent_manager import async_get_agent
        from homeassistant.components.conversation.const import DATA_COMPONENT
        from homeassistant.config_entries import ConfigEntries
        from custom_components.nibbler import async_setup_entry, async_unload_entry, async_reload_entry
        from custom_components.nibbler.conversation import async_setup_entry as add_platform

        hass = _Hass()
        entry = _Entry("entry-test", self._settings())
        entry.add_update_listener, entry.async_on_unload = Mock(), Mock()
        registered = {}
        agent_id = "conversation.test"
        hass.data[DATA_COMPONENT] = SimpleNamespace(get_entity=registered.get)
        def add(entities):
            entity, = entities
            registered[agent_id] = entity
        async def forward(entry, platforms):
            self.assertEqual(tuple(platforms), ("conversation",))
            await add_platform(hass, entry, add)
        async def unload(entry, platforms):
            registered.clear()
            return True
        hass.config_entries = Mock(spec=ConfigEntries)
        hass.config_entries.async_forward_entry_setups.side_effect = forward
        hass.config_entries.async_unload_platforms.side_effect = unload
        self.assertTrue(await async_setup_entry(hass, entry))
        self.assertIsInstance(async_get_agent(hass, agent_id), NibblerConversationEntity)
        entry.add_update_listener.assert_called_once_with(async_reload_entry)
        entry.async_on_unload.assert_called_once_with(entry.add_update_listener.return_value)
        await async_reload_entry(hass, entry)
        hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)
        self.assertTrue(await async_unload_entry(hass, entry))
        self.assertIsNone(async_get_agent(hass, agent_id))
        self.assertNotIn(entry.entry_id, hass.data[DOMAIN])
        hass.config_entries.async_forward_entry_setups.side_effect = RuntimeError("test failure")
        with self.assertRaises(RuntimeError):
            await async_setup_entry(hass, entry)
        self.assertNotIn(entry.entry_id, hass.data[DOMAIN])


if __name__ == "__main__":
    unittest.main()
