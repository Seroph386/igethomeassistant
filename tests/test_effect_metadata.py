"""Synthetic acceptance tests for supplemental lighting-effect metadata.

All entities, models, targets and inference values here are synthetic. No live
Home Assistant state, script, device, Ollama endpoint or household value is
used.
"""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from custom_components.nibbler.const import (
    CONF_AUTHORIZATION_SOURCE,
    CONF_AUTHORIZED_ENTITY_IDS,
    CONF_DEVICE_MODEL,
    CONF_EFFECT_METADATA_JSON,
    CONF_EFFECTS,
    CONF_KNOWN_TARGETS_JSON,
    CONF_NAME,
    CONF_OLLAMA_BASE_URL,
    CONF_OLLAMA_MODEL,
)
from custom_components.nibbler.core.capabilities.metadata import (
    EffectMetadata,
    EffectMetadataStore,
)
from custom_components.nibbler.core.models import AuthorizationBoundary
from custom_components.nibbler.schemas import normalize_settings
from harness.fake_hass import FakeHass
from harness.models import Origin, ScriptResponse, TargetContext, TurnInput
from harness.router import Router, RouterConfig

FIXTURE = Path(__file__).parents[1] / "tests" / "fixtures" / "effect_metadata.json"
FIXTURE_DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
ENTRIES = FIXTURE_DATA["entries"]
EFFECTS = tuple(entry["effect"] for entry in ENTRIES)
AUTH = AuthorizationBoundary(
    source_type="label",
    source_id="label.test_authorized",
    entity_ids=frozenset({"light.test_light"}),
)


def _target(entity_id: str = "light.test_light") -> TargetContext:
    return TargetContext(
        entity_id=entity_id,
        friendly_name="Test Room Light",
        source="configured",
        original_text="Test Room",
    )


def _config(
    *,
    metadata: bool = True,
    device_model: str | None = "MODEL-A",
    live_effects: tuple[str, ...] | None = None,
    apply_disabled: bool = False,
    target_entity_id: str = "light.test_light",
    live_effect_provider=None,
) -> RouterConfig:
    return RouterConfig(
        configured_authorization=AUTH,
        script_enforced_authorization=AUTH,
        policy_provider=lambda: AUTH,
        label_provider={AUTH.source_id: AUTH.entity_ids}.get,
        known_targets={"Test Room": _target(target_entity_id)},
        effects=EFFECTS,
        scripts={
            "resolve": ("script", "test_light_effect_resolve"),
            "discovery": ("script", "test_light_effect_discovery"),
            "apply": ("script", "test_light_effect_apply"),
            "apply_one": ("script", "test_light_effect_apply_one"),
        },
        discovery_from_config=True,
        resolve_from_config=True,
        apply_disabled=apply_disabled,
        effect_metadata=EffectMetadataStore.from_dicts(ENTRIES) if metadata else None,
        device_model=device_model,
        live_effects=EFFECTS if live_effects is None else live_effects,
        live_effect_provider=live_effect_provider or (lambda _: EFFECTS if live_effects is None else live_effects),
    )


def _router(config: RouterConfig | None = None) -> tuple[FakeHass, Router]:
    hass = FakeHass()
    for service in ("test_light_effect_apply", "test_light_effect_apply_one"):
        hass.services.register_response(
            "script", service, ScriptResponse(status="ok", message="Applied.")
        )
    return hass, Router(hass, config or _config(), handoff_transports=[])


def _turn(text: str, conversation_id: str = "conversation-metadata") -> TurnInput:
    return TurnInput(
        text=text,
        conversation_id=conversation_id,
        origin=Origin("user", "test-user"),
    )


async def _pending_labels(router: Router, turn: TurnInput) -> tuple[str, ...]:
    session = await router.sessions.get(turn)
    return tuple(choice.label for choice in session.pending_choices) if session else ()


class EffectMetadataStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = EffectMetadataStore.from_dicts(ENTRIES)

    def _effects(
        self, query: str, *, device_model: str | None = "MODEL-A"
    ) -> tuple[str, ...]:
        result = self.store.filter(
            query,
            EFFECTS,
            entity_id="light.test_light",
            device_model=device_model,
            exclude_phrases=("Test Room",),
        )
        return tuple(candidate.effect for candidate in result.candidates)

    def test_verified_color_and_palette_attributes_are_searchable(self) -> None:
        self.assertIn("Rainbow Glow", self._effects("pink"))
        self.assertIn("Rose Mist", self._effects("pink"))
        result = self.store.filter(
            "pink", EFFECTS, entity_id="light.test_light", device_model="MODEL-A"
        )
        self.assertTrue(all(candidate.verification == "verified" for candidate in result.candidates))

    def test_multiple_attributes_are_anded_before_ranking(self) -> None:
        self.assertEqual(self._effects("pink and blue for Test Room"), ("Rainbow Glow",))
        self.assertNotIn("Rose Mist", self._effects("pink and blue"))

    def test_moods_animation_and_themes_are_searchable(self) -> None:
        self.assertEqual(
            self._effects("relaxing slow transitions"), ("Gentle Fade",)
        )
        self.assertEqual(self._effects("thunderstorm"), ("Thunder Roll",))
        self.assertEqual(self._effects("weather thunderstorm"), ("Thunder Roll",))

    def test_missing_metadata_is_unknown_not_no_effects(self) -> None:
        empty = EffectMetadataStore()
        result = empty.filter("pink", EFFECTS)
        self.assertFalse(result.metadata_available)
        self.assertFalse(empty.has_metadata(live_effects=EFFECTS))
        self.assertTrue(
            all(candidate.verification == "unknown" for candidate in result.candidates)
        )

    def test_inferred_and_verified_entries_are_distinguished(self) -> None:
        result = self.store.filter(
            "relaxing", EFFECTS, entity_id="light.test_light", device_model="MODEL-A"
        )
        pairs = [
            (candidate.effect, candidate.verification) for candidate in result.candidates
        ]
        self.assertIn(("Gentle Fade", "inferred"), pairs)
        self.assertNotIn(("Gentle Fade", "verified"), pairs)

    def test_device_model_compatibility_is_explicit(self) -> None:
        self.assertTrue(
            self.store.is_compatible(
                "Rainbow Glow", entity_id="light.test_light", device_model="MODEL-A"
            )
        )
        self.assertFalse(
            self.store.is_compatible(
                "Rainbow Glow", entity_id="light.test_light", device_model="MODEL-B"
            )
        )
        self.assertNotIn("Rainbow Glow", self._effects("pink blue", device_model="MODEL-B"))

    def test_user_correction_is_local_and_never_expands_authority(self) -> None:
        self.store.correct(
            EffectMetadata(
                effect="Warm Glow",
                colors=["pink"],
                verification="inferred",
                source="local_cache",
            )
        )
        result = self.store.filter(
            "pink", EFFECTS, entity_id="light.test_light", device_model="MODEL-B"
        )
        corrected = [candidate for candidate in result.candidates if candidate.effect == "Warm Glow"]
        self.assertEqual(len(corrected), 1)
        self.assertEqual(corrected[0].source, "user_correction")


class MetadataRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_pink_discovery_filters_without_activation_or_inference(self) -> None:
        turn = _turn("What effects have the color pink in them for Test Room?")
        _, router = _router()
        decision = await router.handle(turn)

        self.assertEqual(decision.route, "deterministic_discover")
        self.assertIn("verified metadata match", decision.speech)
        self.assertIn("Rainbow Glow", decision.speech)
        self.assertIn("Rose Mist", decision.speech)
        self.assertEqual(decision.script_calls, ())
        self.assertFalse(decision.ollama_requested)
        self.assertEqual(decision.execution_owner, "none")
        self.assertEqual(
            await _pending_labels(router, turn), ("Rainbow Glow", "Rose Mist")
        )

    async def test_missing_metadata_still_lists_live_effects(self) -> None:
        turn = _turn("What effects have the color pink in them for Test Room?")
        _, router = _router(_config(metadata=False))
        decision = await router.handle(turn)

        self.assertEqual(decision.route, "deterministic_discover")
        self.assertIn("metadata unavailable; showing live names", decision.speech)
        self.assertTrue(
            any(effect in decision.speech for effect in EFFECTS),
            decision.speech,
        )
        self.assertNotIn("no effects", decision.speech.lower())
        self.assertEqual(decision.script_calls, ())

    async def test_live_effect_list_is_authoritative(self) -> None:
        turn = _turn("What effects have the color pink in them for Test Room?")
        config = _config(
            live_effects=("Rose Mist",),
            live_effect_provider=lambda entity_id: ("Rose Mist",),
        )
        _, router = _router(config)

        decision = await router.handle(turn)

        self.assertEqual(decision.route, "deterministic_discover")
        self.assertIn("Rose Mist", decision.speech)
        self.assertNotIn("Rainbow Glow", decision.speech)
        self.assertEqual(decision.script_calls, ())
        self.assertFalse(decision.ollama_requested)

    async def test_relaxing_slow_and_thunderstorm_discovery_is_deterministic(self) -> None:
        relaxing = _turn("Show relaxing effects with slow transitions for Test Room")
        storm = _turn("What effects have thunderstorm for Test Room?")
        _, router = _router()

        relaxing_decision = await router.handle(relaxing)
        storm_decision = await router.handle(storm)
        self.assertIn("inferred metadata match", relaxing_decision.speech)
        self.assertIn("Gentle Fade", relaxing_decision.speech)
        self.assertIn("verified metadata match", storm_decision.speech)
        self.assertIn("Thunder Roll", storm_decision.speech)
        self.assertFalse(relaxing_decision.ollama_requested)
        self.assertFalse(storm_decision.ollama_requested)
        self.assertEqual(relaxing_decision.script_calls, ())
        self.assertEqual(storm_decision.script_calls, ())

    async def test_followup_preserves_ordered_metadata_choices(self) -> None:
        first = _turn("What effects have pink and blue for Test Room?")
        followup = _turn("the first one")
        hass, router = _router(_config(apply_disabled=False))

        discovery = await router.handle(first)
        preserved = await _pending_labels(router, first)
        followup_decision = await router.handle(followup)

        self.assertEqual(discovery.route, "deterministic_discover")
        self.assertEqual(preserved, ("Rainbow Glow",))
        self.assertEqual(followup_decision.route, "deterministic_followup")
        apply_calls = hass.services.recorded_for(
            "script", "test_light_effect_apply_one"
        )
        self.assertEqual(len(apply_calls), 1)
        self.assertEqual(apply_calls[0].data["effect"], "Rainbow Glow")

    async def test_pre_apply_revalidates_live_effect_compatibility(self) -> None:
        turn = _turn("What effects have pink and blue for Test Room?")
        followup = _turn("the first one")
        live = list(EFFECTS)

        def provider(entity_id: str) -> tuple[str, ...]:
            return tuple(live)

        config = _config(apply_disabled=False, live_effect_provider=provider)
        hass, router = _router(config)

        await router.handle(turn)
        live[:] = ["Rose Mist", "Gentle Fade", "Thunder Roll", "Warm Glow"]
        decision = await router.handle(followup)

        self.assertEqual(decision.route, "refuse")
        self.assertIn("effect is no longer available", " ".join(decision.notes))
        self.assertEqual(hass.services.recorded_for("script", "test_light_effect_apply_one"), ())

    async def test_pre_apply_revalidates_authorization_boundary(self) -> None:
        turn = _turn("What effects have the color pink for Test Room?")
        config = _config(target_entity_id="light.test_other")
        hass, router = _router(config)

        decision = await router.handle(turn)

        self.assertEqual(decision.route, "refuse")
        self.assertIn("outside script authorization", " ".join(decision.notes))
        self.assertEqual(hass.services.calls, [])

    async def test_semantic_apply_asks_for_a_choice_without_llama(self) -> None:
        turn = _turn("Set a pink and blue effect for Test Room")
        hass, router = _router(_config(apply_disabled=False))

        decision = await router.handle(turn)

        self.assertEqual(decision.route, "clarify")
        calls = hass.services.recorded_for("script", "test_light_effect_apply")
        self.assertEqual(len(calls), 0)
        self.assertEqual(await _pending_labels(router, turn), ("Rainbow Glow",))
        self.assertFalse(decision.ollama_requested)


class IntegrationMetadataSettingsTests(unittest.TestCase):
    def test_local_metadata_is_configurable_without_household_values(self) -> None:
        settings = normalize_settings(
            {
                CONF_NAME: "Test Agent",
                CONF_OLLAMA_BASE_URL: "http://inference.invalid",
                CONF_OLLAMA_MODEL: "test-model",
                CONF_AUTHORIZATION_SOURCE: "label:test-label",
                CONF_AUTHORIZED_ENTITY_IDS: "light.test_light",
                CONF_KNOWN_TARGETS_JSON: "{}",
                CONF_EFFECTS: "Rainbow Glow, Rose Mist",
                CONF_EFFECT_METADATA_JSON: json.dumps(ENTRIES),
                CONF_DEVICE_MODEL: "MODEL-A",
            }
        )
        store = EffectMetadataStore.from_dicts(settings[CONF_EFFECT_METADATA_JSON])

        self.assertEqual(settings[CONF_DEVICE_MODEL], "MODEL-A")
        self.assertTrue(
            store.has_metadata(
                entity_id="light.test_light",
                device_model="MODEL-A",
                live_effects=settings[CONF_EFFECTS],
            )
        )


if __name__ == "__main__":
    unittest.main()
