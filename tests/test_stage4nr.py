"""Stage 4N-R behavioral regressions; all services and state are in memory."""

import asyncio
from dataclasses import replace
import unittest

from custom_components.nibbler.core.authorization import verify_authorization
from custom_components.nibbler.core.capabilities.metadata import EffectMetadataStore
from custom_components.nibbler.core.models import Origin, ScriptResponse
from custom_components.nibbler.core.session import SessionStore
from custom_components.nibbler.outcomes import OutcomeStore
from .test_effect_metadata import AUTH, EFFECTS, _config, _router, _turn


class ChoiceGateTests(unittest.IsolatedAsyncioTestCase):
    async def pending(self, config=None, origin=None):
        hass, router = _router(config)
        initial = _turn("What effects have pink for Test Room?")
        if origin:
            initial = replace(initial, origin=origin)
        await router.handle(initial)
        return hass, router, initial

    async def test_native_ordinal_command_disarms_choice(self):
        hass, router, initial = await self.pending()
        for text, affirmative in [("Turn off the first light", False), ("the first one", True)]:
            result = await router.handle(replace(initial, text=text))
            if not affirmative:
                self.assertEqual(result.route, "pass_to_pipeline")
            self.assertNotEqual(result.execution_owner, "custom")
        self.assertFalse(hass.services.calls)
        self.assertIsNone((await router.sessions.get(initial)).single_use_token)

    async def test_concurrent_choice_reserved_before_delayed_service(self):
        hass, router, initial = await self.pending()
        turn = replace(initial, text="Use the first one")
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(call):
            entered.set()
            await release.wait()
            return ScriptResponse(status="ok")

        hass.services.register("script", "test_light_effect_apply_one", delayed)
        first = asyncio.create_task(router.handle(turn))
        await asyncio.wait_for(entered.wait(), 1)
        self.assertIsNone((await router.sessions.get(turn)).single_use_token)
        second = asyncio.create_task(router.handle(turn))
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        release.set()
        decisions = await asyncio.wait_for(asyncio.gather(first, second), 1)
        self.assertEqual([d.execution_owner for d in decisions], ["custom", "none"])
        self.assertEqual(len(hass.services.calls), 1)

    async def test_observed_session_isolation(self):
        hass, router, initial = await self.pending()
        await router.handle(replace(initial, text="Turn off the first light", conversation_id="other"))
        self.assertEqual((await router.handle(replace(initial, text="the second one"))).execution_owner, "custom")
        self.assertEqual(len(hass.services.calls), 1)

    async def test_originating_hardware_is_not_a_speaker(self):
        for origin in (Origin("satellite", "sat-test"), Origin("device", "device-test"), Origin("anonymous")):
            hass, router, initial = await self.pending(origin=origin)
            decision = await router.handle(replace(initial, text="the first one"))
            self.assertEqual(decision.route, "refuse")
            self.assertFalse(hass.services.calls)

    async def test_same_conversation_different_satellites_do_not_share_context(self):
        hass, router = _router()
        first = replace(
            _turn("What effects have pink for Test Room?"),
            origin=Origin("anonymous"),
            satellite_id="satellite-a",
        )
        second = replace(
            first, satellite_id="satellite-b", text="Use effect Rose Mist"
        )

        await router.handle(first)
        self.assertIsNone(await router.sessions.get(second))
        decision = await router.handle(second)

        self.assertFalse((await router.sessions.get(second)).pending_choices)
        self.assertEqual(decision.execution_owner, "none")
        self.assertFalse(hass.services.calls)

    async def test_named_context_command_requires_anonymous_speaker_identity(self):
        for origin in (Origin("satellite", "sat-test"), Origin("device", "device-test"), Origin("anonymous")):
            hass, router, initial = await self.pending(origin=origin)
            await router.handle(initial)
            decision = await router.handle(replace(initial, text="Use effect Rose Mist"))
            self.assertEqual(decision.route, "refuse")
            self.assertFalse(hass.services.calls)

    async def test_native_command_removes_contextual_target_authority(self):
        hass, router, initial = await self.pending()
        await router.handle(initial)
        native = await router.handle(replace(initial, text="Turn off the first light"))
        self.assertEqual(native.execution_owner, "native")

        decision = await router.handle(replace(initial, text="Use effect Rose Mist"))

        self.assertEqual(decision.execution_owner, "none")
        self.assertFalse(hass.services.calls)
        session = await router.sessions.get(initial)
        self.assertIsNotNone(session.last_target)  # display history only
        self.assertIsNone(session.actionable_target)

    async def test_named_effect_with_valid_binding_is_actionable(self):
        hass, router, initial = await self.pending()
        await router.handle(initial)

        decision = await router.handle(replace(initial, text="Use effect Rose Mist"))

        self.assertEqual(decision.route, "deterministic_apply")
        calls = hass.services.recorded_for("script", "test_light_effect_apply")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].data["effect"], "Rose Mist")

    async def test_model_cannot_establish_or_override_choice_intent(self):
        for text, confidence, index in [
            ("I do not want to choose anything", 0.99, 1),
            ("Use Rainbow Glow", 0.0, 1),
            ("Use Rainbow Glow", 0.99, 2),
            ("Use Rainbow Glow or Rose Mist", 0.99, 1),
        ]:
            with self.subTest(text=text, confidence=confidence, index=index):
                hass, router, initial = await self.pending()
                router.ollama.responses.append(dict(schema_version=1, route="followup_replace",
                                                  confidence=confidence, choice_index=index, effect_text="Rainbow Glow"))
                decision = await router.handle(replace(initial, text=text))
                self.assertEqual(decision.execution_owner, "none")
                self.assertFalse(hass.services.calls)

    async def test_model_choice_rechecks_current_authority_and_capability(self):
        for revoke in ("policy", "missing_policy", "missing_label", "changed_label", "device", "model"):
            with self.subTest(revoke=revoke):
                hass, router, initial = await self.pending()
                if revoke == "policy":
                    router.context.script_enforced_authorization = None
                elif revoke == "missing_policy":
                    router.context.policy_provider = None
                elif revoke == "missing_label":
                    router.context.label_provider = None
                elif revoke == "changed_label":
                    router.context.label_provider = lambda _: frozenset()
                elif revoke == "device":
                    router.context.live_effect_provider = lambda _: ()
                else:
                    router.context.model_provider = lambda _: "OTHER"
                router.ollama.responses.append(dict(schema_version=1, route="followup_replace",
                                                  confidence=0.98, effect_text="Rainbow Glow"))
                result = await router.handle(replace(initial, text="Use Rainbow Glow"))
                self.assertTrue(result.ollama_requested)
                self.assertEqual(result.route, "refuse")
                self.assertFalse(hass.services.calls)

    async def test_empty_unavailable_and_cached_catalogs(self):
        for live, words in [((), "empty effect list"), (None, "not selectable")]:
            with self.subTest(live=live):
                hass, router, initial = await self.pending()
                router.context.live_effect_provider = lambda _: live
                follow = await router.handle(replace(initial, text="the first one"))
                self.assertEqual(follow.route, "refuse")
                discovery = await router.handle(initial)
                self.assertIn(words, discovery.speech)
                self.assertEqual((await router.sessions.get(initial)).pending_choices, ())
                self.assertFalse(hass.services.calls)

    async def test_mixed_evidence_and_negation(self):
        config = _config()
        config.effect_metadata = EffectMetadataStore.from_dicts([
            {"effect": effect, "colors": ["pink"], "verification": level}
            for effect, level in zip(EFFECTS, ["verified", "inferred", "unknown"])
        ])
        hass, router = _router(config)
        result = await router.handle(_turn("Show pink effects for Test Room"))
        for name, level in zip(EFFECTS, ["verified", "inferred", "unknown"]):
            self.assertIn(f"{name} ({level} metadata match)", result.speech)
        for text in ("Show effects without pink for Test Room", "Set a pink effect but not Rose Mist for Test Room"):
            result = await router.handle(_turn(text))
            self.assertEqual(result.route, "clarify")
            self.assertIsNone((await router.sessions.get(_turn(text))).single_use_token)
        self.assertFalse(hass.services.calls)

    async def test_bad_script_responses_are_not_success(self):
        for bad in (None, {}, {"status": "novel"}, ScriptResponse("ok", data=[])):
            with self.subTest(bad=bad):
                hass, router, initial = await self.pending()
                hass.services.register("script", "test_light_effect_apply_one", lambda _: bad)
                result = await router.handle(replace(initial, text="the first one"))
                self.assertEqual(result.route, "refuse")
                self.assertIsNone((await router.sessions.get(initial)).last_effect)

    async def test_hard_storage_limits(self):
        sessions = SessionStore(capacity=2)
        for i in range(4):
            await sessions.get_or_create(_turn("test", str(i)))
        self.assertEqual(len(await sessions.snapshot()), 2)
        self.assertIsNone(await sessions.get(_turn("test", "0")))
        outcomes = OutcomeStore(capacity=2)
        def payload(i):
            return dict(kind="refusal", reason="test", prompt_text="Declined", origin_kind="user",
                        origin_id="test-user", conversation_id=str(i), outcome_id=str(i))
        for i in range(2):
            await outcomes.record(payload(i))
            await outcomes.clear(_turn("test", str(i)))
        with self.assertRaisesRegex(ValueError, "capacity"):
            await outcomes.record(payload(2))
        self.assertEqual((await outcomes.record(payload(0)))["status"], "duplicate")


class IndependentPolicyAndMetadataTests(unittest.TestCase):
    def test_membership_requires_independent_nonexpanding_policy(self):
        expanded = replace(AUTH, entity_ids=AUTH.entity_ids | {"light.test_other"})
        restricted = replace(expanded, allowlist=AUTH.entity_ids)
        for configured, script in [(expanded, AUTH), (expanded, restricted), (AUTH, None)]:
            result = verify_authorization(configured=configured, script_enforced=script)
            self.assertFalse(result.compatible)
            self.assertFalse(result.effective_entities)

    def test_scoped_and_incomplete_evidence(self):
        store = EffectMetadataStore.from_dicts([
            {"effect": "A", "colors": ["pink"], "device_model": "X", "verification": "verified"},
            {"effect": "B", "colors": ["pink"], "moods": ["slow"], "themes": ["blue"]},
            {"effect": "C", "colors": ["pink", "blue"], "speed": "slow", "moods": ["calm"]},
            {"effect": "D", "description": "pink and blue", "verification": "verified"},
            {"effect": "E", "themes": ["fuchsia"]},
        ])
        def names(query, model=None):
            return [c.effect for c in store.filter(query, "ABCDE", device_model=model).candidates]
        self.assertNotIn("A", names("pink"))
        self.assertIn("A", names("pink", "X"))
        self.assertEqual(names("slow pink and blue relaxing"), ["C"])
        self.assertNotIn("D", names("pink"))
        self.assertEqual(names("theme fuchsia"), ["E"])
        self.assertEqual(names("color fuchsia"), [])
        self.assertEqual(names("not pink"), [])
        self.assertTrue(store.filter("green", "ABCD").metadata_available)

    def test_specific_metadata_overrides_generic_conflict(self):
        store = EffectMetadataStore.from_dicts([
            {"effect": "X", "colors": ["pink"], "verification": "verified",
             "source": "generic"},
            {"effect": "X", "colors": ["pink"], "entity_id": "light.test_light",
             "device_model": "MODEL-A", "verification": "inferred",
             "source": "device-specific"},
        ])

        result = store.filter(
            "pink", "X", entity_id="light.test_light", device_model="MODEL-A"
        )

        self.assertEqual(
            [(candidate.verification, candidate.source) for candidate in result.candidates],
            [("inferred", "device-specific")],
        )

    def test_explicit_speed_and_animation_queries_are_distinct(self):
        store = EffectMetadataStore.from_dicts([
            {"effect": "A", "speed": "fast", "animation": ["slow pulse"]},
            {"effect": "B", "speed": "slow", "animation": ["rapid flashes"]},
        ])
        names = lambda query: [c.effect for c in store.filter(query, "AB").candidates]

        self.assertEqual(names("speed fast"), ["A"])
        self.assertEqual(names("animation slow"), ["A"])
