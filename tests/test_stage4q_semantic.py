"""Generalized Stage 4Q regressions for bounded semantic inference.

No household alias, entity ID, room name, script ID or real effect catalog
appears here. The inference client is scripted and executes no network call.
"""

from __future__ import annotations

from dataclasses import replace
import json
import unittest

from custom_components.nibbler.core.models import (
    AuthorizationBoundary,
    ScriptResponse,
    TargetContext,
)
from custom_components.nibbler.core.semantic import FakeSemanticInferenceClient
from harness.benchmark import run_benchmark
from harness.fake_hass import FakeHass
from harness.models import Origin, TurnInput
from harness.router import Router, RouterConfig

EFFECTS = ("Forest", "Aurora")
AUTH = AuthorizationBoundary(
    source_type="label",
    source_id="label.test_authorized",
    entity_ids=frozenset({
        "light.test_one",
        "light.test_two",
        "light.test_hidden",
    }),
)


def _facts(effects: tuple[str, ...] = EFFECTS) -> dict[str, dict[str, object]]:
    return {
        "light.test_one": {
            "entity_id": "light.test_one",
            "friendly_name": "First Light",
            "exposed": True,
            "available": True,
            "effect_list": effects,
            "members": (),
            "area_id": "test_area",
        },
        "light.test_two": {
            "entity_id": "light.test_two",
            "friendly_name": "Second Light",
            "exposed": True,
            "available": True,
            "effect_list": effects,
            "members": (),
            "area_id": "test_area",
        },
        "light.test_hidden": {
            "entity_id": "light.test_hidden",
            "friendly_name": "Hidden Light",
            "exposed": False,
            "available": True,
            "effect_list": effects,
            "members": (),
            "area_id": "test_area",
        },
    }


def _turn(text: str, *, satellite: bool = False) -> TurnInput:
    return TurnInput(
        text=text,
        conversation_id="conversation-stage4q",
        origin=Origin("anonymous" if satellite else "user", None if satellite else "test-user"),
        satellite_id="satellite.test" if satellite else None,
    )


def _proposal(
    intent: str,
    *,
    capability: int | None = 0,
    target: int | None = None,
    value: int | None = None,
    confidence: float = 0.9,
) -> dict[str, object]:
    """Script a refined-contract payload using bounded candidate indices."""

    return {
        "schema_version": 2,
        "intent": intent,
        "capability": capability,
        "target": target,
        "value": value,
        "confidence": confidence,
    }


def _config(
    *,
    effects: tuple[str, ...] = EFFECTS,
    facts: dict[str, dict[str, object]] | None = None,
    responses: tuple[dict[str, object] | None, ...] = (),
) -> RouterConfig:
    values = facts if facts is not None else _facts(effects)
    config = RouterConfig(
        configured_authorization=AUTH,
        script_enforced_authorization=AUTH,
        policy_provider=lambda: AUTH,
        label_provider={AUTH.source_id: AUTH.entity_ids}.get,
        known_targets={},
        effects=effects,
        live_effects=effects,
        live_effect_provider=lambda entity_id: tuple(values[entity_id]["effect_list"]),
        discovery_from_config=True,
        resolve_from_config=True,
        apply_disabled=False,
        entity_facts_provider=values.get,
        entity_ids_provider=lambda: tuple(values),
        area_entities_provider=lambda _area: tuple(values),
        area_name_provider=lambda area: "Test Area" if area == "test_area" else None,
        satellite_area_provider=lambda turn: "test_area" if turn.satellite_id else None,
        scripts={
            "resolve": ("script", "test_light_effect_resolve"),
            "discovery": ("script", "test_light_effect_discovery"),
            "apply": ("script", "test_light_effect_apply"),
            "apply_one": ("script", "test_light_effect_apply_one"),
        },
    )
    config.semantic_client = FakeSemanticInferenceClient(responses)
    return config


def _router(
    config: RouterConfig,
    apply_response: ScriptResponse | None = None,
) -> tuple[FakeHass, Router, FakeSemanticInferenceClient]:
    hass = FakeHass()
    if apply_response is None:
        apply_response = ScriptResponse(
            status="partial",
            data={
                "results": [
                    {"friendly_name": "First Light", "status": "service_accepted"},
                    {"friendly_name": "Second Light", "status": "service_accepted"},
                ],
                "resolved_effect": "Forest",
                "target": "Test Area",
                "physical_state_verified": False,
            },
        )
    hass.services.register_response("script", "test_light_effect_apply", apply_response)
    hass.services.register_response("script", "test_light_effect_apply_one", apply_response)
    router = Router(hass, config, handoff_transports=[])
    return hass, router, config.semantic_client


class Stage4QInferenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_effect_without_keyword_stays_deterministic(self) -> None:
        config = _config()
        hass, router, client = _router(config)
        decision = await router.handle(_turn("Set the lights to Forest.", satellite=True))

        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(client.recorded(), ())
        self.assertFalse(decision.semantic_requested)
        self.assertEqual(decision.inference_calls, 0)
        self.assertEqual(len(hass.services.calls), 1)
        self.assertEqual(hass.services.calls[0].data, {"effect": "Forest"})

    async def test_semantic_equivalent_uses_exact_candidate(self) -> None:
        proposal = _proposal("apply", target=0, value=0)
        config = _config(responses=(proposal,))
        hass, router, client = _router(config)
        decision = await router.handle(
            _turn("Give the room a woodland feel.", satellite=True)
        )

        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(hass.services.calls[0].target, {"entity_id": "area:test_area"})
        self.assertEqual(hass.services.calls[0].data, {"effect": "Forest"})
        self.assertIn("semantic_value_inferred", decision.notes)
        self.assertIn("semantic_target_context", decision.notes)
        self.assertEqual(
            decision.semantic_proposal,
            {
                "intent": "apply",
                "capability": "lighting",
                "target_text": "here",
                "value": "Forest",
                "value_text": None,
                "match_type": "inferred",
                "confidence": 0.9,
                "reason": "semantic_proposal",
            },
        )
        self.assertEqual(len(client.recorded()), 1)
        self.assertEqual(decision.inference_calls, 1)

    async def test_exact_supported_value_beats_inferred_equivalent(self) -> None:
        effects = ("Forest", "Forest Grove")
        proposal = _proposal("apply", target=0, value=0)
        config = _config(effects=effects, responses=(proposal,))
        hass, router, _client = _router(config)
        decision = await router.handle(_turn("Make it Forest.", satellite=True))

        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(hass.services.calls[0].data, {"effect": "Forest"})
        self.assertIn("semantic_value_exact", decision.notes)

    async def test_explicit_target_overrides_satellite_room_context(self) -> None:
        proposal = _proposal("apply", target=3, value=0)
        config = _config(responses=(proposal,))
        hass, router, client = _router(config)
        decision = await router.handle(
            _turn("Give the Second Light a woodland feel.", satellite=True)
        )

        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(hass.services.calls[0].target, {"entity_id": "light.test_two"})
        self.assertIn("semantic_target_explicit", decision.notes)
        request = client.recorded()[0]
        targets = [item["label"] for item in json.loads(request.user)["targets"]]
        self.assertIn("Second Light", targets)
        self.assertNotIn("Hidden Light", request.user)

    async def test_unsupported_effect_fails_closed(self) -> None:
        proposal = _proposal("apply", target=0, value=9)
        config = _config(responses=(proposal,))
        hass, router, _client = _router(config)
        decision = await router.handle(
            _turn("Give the room a sunset feel.", satellite=True)
        )

        self.assertEqual(decision.route, "clarify")
        self.assertEqual(decision.execution_owner, "none")
        self.assertEqual(list(hass.services.calls), [])
        self.assertTrue(decision.semantic_requested)
        self.assertIsNone(decision.semantic_proposal)
        self.assertTrue(
            any(note.startswith("semantic_error:invalid_proposal") for note in decision.notes)
        )

    async def test_ambiguous_semantic_request_clarifies(self) -> None:
        proposal = _proposal("clarify", capability=None, target=None)
        config = _config(responses=(proposal,))
        hass, router, _client = _router(config)
        decision = await router.handle(
            _turn("Give the room something calm.", satellite=True)
        )

        self.assertEqual(decision.route, "clarify")
        self.assertEqual(list(hass.services.calls), [])
        self.assertIn("little more information", decision.speech)
        self.assertIn("semantic_intent:clarify", decision.notes)

    async def test_capability_revocation_refuses_after_valid_proposal(self) -> None:
        facts = _facts()
        proposal = _proposal("apply", target=0, value=0)
        config = _config(facts=facts, responses=(proposal,))
        hass, router, _client = _router(config)
        facts["light.test_one"]["effect_list"] = ()
        facts["light.test_two"]["effect_list"] = ()
        decision = await router.handle(
            _turn("Give the room a woodland feel.", satellite=True)
        )

        self.assertEqual(decision.route, "refuse")
        self.assertEqual(list(hass.services.calls), [])
        self.assertIn("effect unsupported on discovered targets", decision.notes)

    async def test_native_color_disarms_pending_context_without_inference(self) -> None:
        config = _config()
        hass, router, client = _router(config)
        intro = _turn("What effects are available here?", satellite=True)
        discovery = await router.handle(intro)
        self.assertEqual(discovery.route, "deterministic_discover")
        self.assertTrue((await router.sessions.get(intro)).pending_choices)

        decision = await router.handle(_turn("Make it blue.", satellite=True))
        self.assertEqual(decision.route, "pass_to_pipeline")
        self.assertEqual(decision.execution_owner, "native")
        self.assertFalse(
            any(call.service == "test_light_effect_apply" for call in hass.services.calls)
        )
        self.assertFalse((await router.sessions.get(intro)).awaiting_followup)
        self.assertIsNone((await router.sessions.get(intro)).single_use_token)
        self.assertEqual(client.recorded(), ())
        self.assertEqual(decision.inference_calls, 0)

    async def test_discovery_to_action_uses_presented_effect(self) -> None:
        proposal = _proposal("discover", target=0)
        config = _config(responses=(proposal,))
        hass, router, _client = _router(config)
        intro = replace(
            _turn("What can this room do?", satellite=True),
            origin=Origin("user", "test-user"),
        )
        discovery = await router.handle(intro)

        self.assertEqual(discovery.route, "deterministic_discover")
        self.assertIn("Aurora", discovery.speech)
        session = await router.sessions.get(intro)
        second = next(choice for choice in session.pending_choices if choice.index == 2)

        applied = await router.handle(
            replace(
                _turn("Use the second one.", satellite=True),
                origin=Origin("user", "test-user"),
            )
        )
        self.assertEqual(applied.execution_owner, "custom")
        self.assertFalse(applied.semantic_requested)
        self.assertEqual(hass.services.calls[0].data, {"effect": second.effect_key})

    async def test_unfamiliar_catalog_cannot_supply_a_value(self) -> None:
        proposal = _proposal("apply", target=0, value=9)
        config = _config(effects=("Borealis", "Ember"), responses=(proposal,))
        hass, router, client = _router(config)
        decision = await router.handle(
            _turn("Make the room feel like a forest.", satellite=True)
        )

        self.assertEqual(decision.route, "clarify")
        self.assertEqual(list(hass.services.calls), [])
        payload = json.loads(client.recorded()[0].user)
        self.assertEqual(payload["capabilities"][0]["values"], ["Borealis", "Ember"])
        self.assertTrue(
            any(note.startswith("semantic_error:invalid_proposal") for note in decision.notes)
        )

    async def test_explicit_unexposed_target_is_not_disclosed_or_executed(self) -> None:
        proposal = _proposal("apply", target=9, value=0)
        config = _config(responses=(proposal,))
        hass, router, client = _router(config)
        decision = await router.handle(
            _turn("Give the Hidden Light a woodland feel.", satellite=True)
        )

        self.assertEqual(decision.route, "clarify")
        self.assertEqual(list(hass.services.calls), [])
        request = client.recorded()[0]
        payload = json.loads(request.user)
        self.assertNotIn("Hidden Light", payload["targets"])
        self.assertNotIn("Hidden Light", decision.speech)
        self.assertTrue(
            any(note.startswith("semantic_error:invalid_proposal") for note in decision.notes)
        )

    async def test_prompt_is_bounded_and_excludes_unexposed_inventory(self) -> None:
        many = {
            f"light.public_{index}": {
                "entity_id": f"light.public_{index}",
                "friendly_name": f"Public Light {index}",
                "exposed": True,
                "available": True,
                "effect_list": tuple(f"Effect {value}" for value in range(40)),
                "members": (),
                "area_id": "test_area",
            }
            for index in range(30)
        }
        many.update(_facts())
        proposal = _proposal("clarify", capability=None, target=None)
        config = _config(facts=many, responses=(proposal,))
        _hass, router, client = _router(config)
        await router.handle(_turn("Give the room something interesting.", satellite=True))

        request = client.recorded()[0]
        payload = json.loads(request.user)
        self.assertLessEqual(len(payload["targets"]), 11)
        self.assertLessEqual(len(payload["capabilities"][0]["values"]), 16)
        self.assertLessEqual(
            request.format_schema["properties"]["value"]["maximum"], 15
        )
        self.assertNotIn("Hidden Light", request.user)
        self.assertLess(request.prompt_chars, 3000)


    async def test_failed_proposal_never_falls_back_to_second_inference(self) -> None:
        config = _config(responses=(None,))
        hass, router, client = _router(config)
        decision = await router.handle(
            _turn("Give the room a woodland feel.", satellite=True)
        )

        self.assertEqual(decision.route, "clarify")
        self.assertEqual(decision.inference_calls, 1)
        self.assertFalse(decision.ollama_requested)
        self.assertEqual(len(client.recorded()), 1)
        self.assertEqual(len(router.ollama.recorded()), 0)
        self.assertEqual(list(hass.services.calls), [])

    async def test_native_and_exact_commands_never_request_inference(self) -> None:
        texts = (
            "Set the lights to Forest.",
            "Make it blue.",
            "Dim the lights.",
            "Play some music.",
            "Do not change the lights.",
        )
        for text in texts:
            with self.subTest(text=text):
                hass, router, client = _router(_config())
                decision = await router.handle(_turn(text, satellite=True))
                self.assertEqual(client.recorded(), ())
                self.assertEqual(decision.inference_calls, 0)
                self.assertFalse(decision.semantic_requested)
                if text == "Set the lights to Forest.":
                    self.assertEqual(decision.route, "deterministic_apply")
                else:
                    self.assertEqual(decision.execution_owner, "native")
                    self.assertEqual(list(hass.services.calls), [])


class Stage4QBenchmarkTests(unittest.IsolatedAsyncioTestCase):
    async def test_benchmark_reports_quality_prompt_and_latency_separately(self) -> None:
        report = await run_benchmark()

        self.assertEqual(report["quality"]["passed"], report["quality"]["total"])
        self.assertEqual(report["network_requests"], 0)
        self.assertFalse(report["real_ollama_latency_measured"])
        self.assertLessEqual(report["prompt_size_chars"]["max"], 3000)
        self.assertGreater(report["provider_latency_ms"]["count"], 0)
        self.assertGreater(report["deterministic_processing_ms"]["count"], 0)


class Stage4QContractTests(unittest.TestCase):
    def test_low_confidence_proposal_is_not_actionable(self) -> None:
        proposal = _proposal("apply", target=0, value=0, confidence=0.2)
        config = _config(responses=(proposal,))
        _hass, router, _client = _router(config)
        import asyncio

        decision = asyncio.run(
            router.handle(_turn("Give the room a woodland feel.", satellite=True))
        )
        self.assertEqual(decision.route, "clarify")
        self.assertEqual(decision.semantic_error, "low_confidence")
