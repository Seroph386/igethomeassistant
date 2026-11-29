"""Generalized Stage 4R regressions for response ownership and steering.

All targets, rooms, effects and utterances are synthetic. The policy is
configured explicitly; no household alias or production entity appears here.
"""

from __future__ import annotations

import unittest

from custom_components.nibbler.core.models import (
    AuthorizationBoundary,
    ScriptResponse,
    TargetContext,
)
from custom_components.nibbler.core.response_policy import (
    ResponsePolicyConfig,
    ResponsePolicyContext,
    evaluate_response_policy,
)
from custom_components.nibbler.core.responses import summarize_execution

from harness.fake_hass import FakeHass
from harness.models import Origin, TurnInput
from harness.router import Router, RouterConfig

EFFECTS = ("Forest", "Aurora")
AUTH = AuthorizationBoundary(
    source_type="label",
    source_id="label.test_authorized",
    entity_ids=frozenset({"light.test_one", "light.test_two", "light.test_hidden"}),
)
QUIET = ResponsePolicyConfig(
    mode="silent_same_area_observable_success", concise_success="Done."
)


def _facts(*, area: str = "test_area", observable: bool = True, sensitive: bool = False):
    def fact(entity_id: str) -> dict[str, object]:
        return {
            "entity_id": entity_id,
            "friendly_name": "First Light" if entity_id.endswith("one") else "Second Light",
            "exposed": entity_id != "light.test_hidden",
            "available": True,
            "effect_list": EFFECTS if observable else (),
            "observable": observable,
            "sensitive": sensitive,
            "members": (),
            "area_id": area,
        }

    return {
        "light.test_one": fact("light.test_one"),
        "light.test_two": fact("light.test_two"),
        "light.test_hidden": fact("light.test_hidden"),
        "light.test_group": {
            "entity_id": "light.test_group",
            "friendly_name": "Test Group",
            "exposed": True,
            "available": True,
            "effect_list": (),
            "members": ("light.test_one", "light.test_two"),
            "area_id": area,
        },
    }


def _turn(
    text: str,
    *,
    satellite: str | None = None,
    conversation_id: str = "conversation-stage4r",
    continuation: bool = False,
) -> TurnInput:
    return TurnInput(
        text=text,
        conversation_id=conversation_id,
        origin=Origin("anonymous" if satellite else "user", None if satellite else "test-user"),
        satellite_id=satellite,
        invocation="pipeline",
        agent_owned_continuation=continuation,
    )


def _config(
    *,
    facts=None,
    policy: ResponsePolicyConfig | None = None,
    satellite_area: str | None = "test_area",
    known_targets: dict[str, TargetContext] | None = None,
) -> RouterConfig:
    values = facts if facts is not None else _facts()
    return RouterConfig(
        configured_authorization=AUTH,
        script_enforced_authorization=AUTH,
        policy_provider=lambda: AUTH,
        label_provider={AUTH.source_id: AUTH.entity_ids}.get,
        known_targets=known_targets or {},
        effects=EFFECTS,
        live_effects=EFFECTS,
        live_effect_provider=lambda entity_id: tuple(values[entity_id]["effect_list"]),
        discovery_from_config=True,
        resolve_from_config=True,
        entity_facts_provider=values.get,
        entity_ids_provider=lambda: tuple(values),
        area_entities_provider=lambda area: tuple(
            key for key, value in values.items() if value.get("area_id") == area
        ),
        area_name_provider=lambda area: "Test Area" if area == "test_area" else None,
        satellite_area_provider=(
            (lambda turn: satellite_area if turn.satellite_id else None)
            if satellite_area
            else None
        ),
        response_policy=policy or ResponsePolicyConfig(),
        scripts={
            "resolve": ("script", "test_light_effect_resolve"),
            "discovery": ("script", "test_light_effect_discovery"),
            "apply": ("script", "test_light_effect_apply"),
            "apply_one": ("script", "test_light_effect_apply_one"),
        },
    )


def _apply_response(*, area: str = "test_area") -> ScriptResponse:
    return ScriptResponse(
        status="ok",
        data={
            "results": [
                {
                    "entity_id": "light.test_one",
                    "friendly_name": "First Light",
                    "outcome": "service_accepted",
                    "area": area,
                },
                {
                    "entity_id": "light.test_two",
                    "friendly_name": "Second Light",
                    "outcome": "service_accepted",
                    "area": area,
                },
            ],
            "resolved_effect": "Forest",
            "target": "Test Area",
            "physical_state_verified": False,
        },
    )


def _router(config: RouterConfig, response: ScriptResponse | None = None):
    hass = FakeHass()
    hass.services.register_response(
        "script", "test_light_effect_apply", response or _apply_response()
    )
    return hass, Router(hass, config, handoff_transports=[])


class Stage4RResponsePolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_area_observable_success_is_quiet(self) -> None:
        hass, router = _router(_config(policy=QUIET))
        decision = await router.handle(
            _turn("Set the lights to Forest.", satellite="satellite.test")
        )

        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(decision.speech, "")
        self.assertEqual(decision.response_mode, "silent_same_area_observable_success")
        self.assertTrue(decision.response_policy_evidence["eligible"])
        self.assertEqual(decision.response_policy_evidence["satellite_area"], "test_area")
        self.assertEqual(len(hass.services.calls), 1)
        self.assertFalse(decision.semantic_requested)
        self.assertIn("route_total", [span.name for span in decision.telemetry.spans])

    async def test_other_area_success_is_concise_and_spoken(self) -> None:
        _, router = _router(_config(policy=QUIET, satellite_area="other_area"))
        decision = await router.handle(
            _turn("Set the effect on First Light to Forest.", satellite="satellite.test")
        )

        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(decision.speech, "Done.")
        self.assertEqual(decision.response_mode, "concise_success")
        self.assertEqual(decision.response_policy_evidence["reason"], "outside_or_unknown_area")
        self.assertEqual(
            tuple(decision.response_policy_evidence["outside_area"]),
            ("light.test_one", "light.test_two"),
        )

    async def test_unknown_context_never_becomes_quiet(self) -> None:
        _, router = _router(_config(policy=QUIET, satellite_area=None))
        decision = await router.handle(_turn("Set the effect on First Light to Forest."))

        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(decision.speech, "Done.")
        self.assertEqual(decision.response_mode, "concise_success")
        self.assertEqual(decision.response_policy_evidence["reason"], "unknown_satellite_area")

    async def test_sensitive_or_non_observable_success_keeps_full_report(self) -> None:
        for override in ({"sensitive": True}, {"observable": False}):
            with self.subTest(override=override):
                facts = _facts()
                for entity_id in ("light.test_one", "light.test_two"):
                    facts[entity_id].update(override)
                _, router = _router(_config(policy=QUIET, facts=facts))
                decision = await router.handle(
                    _turn("Set the lights to Forest.", satellite="satellite.test")
                )
                self.assertEqual(decision.response_mode, "verbose")
                self.assertIn("accepted", decision.speech)
                self.assertEqual(decision.response_policy_evidence["reason"], "not_quietable")

    async def test_failure_clarification_and_discovery_remain_spoken(self) -> None:
        failure = ScriptResponse(status="unavailable", message="script unavailable")
        _, failed_router = _router(_config(policy=QUIET), failure)
        failed = await failed_router.handle(
            _turn("Set the lights to Forest.", satellite="satellite.test")
        )
        self.assertEqual(failed.route, "refuse")
        self.assertTrue(failed.speech)
        self.assertEqual(failed.response_mode, "verbose")

        _, clear_router = _router(_config(policy=QUIET))
        clarification = await clear_router.handle(_turn("Set the light effects to Forest."))
        self.assertEqual(clarification.route, "clarify")
        self.assertTrue(clarification.speech)
        self.assertEqual(clarification.response_mode, "verbose")

        _, discovery_router = _router(_config(policy=QUIET))
        discovery = await discovery_router.handle(
            _turn("What lighting effects are available for Test Area?", satellite="satellite.test")
        )
        self.assertEqual(discovery.route, "deterministic_discover")
        self.assertTrue(discovery.speech)
        self.assertEqual(discovery.response_mode, "verbose")

    async def test_default_profile_preserves_existing_verbose_speech(self) -> None:
        _, router = _router(_config())
        decision = await router.handle(
            _turn("Set the lights to Forest.", satellite="satellite.test")
        )
        self.assertEqual(decision.response_mode, "verbose")
        self.assertEqual(decision.response_policy_evidence, {})
        self.assertIn("Forest effect on Test Area", decision.speech)

    def test_response_mode_is_configurable_from_portable_mapping(self) -> None:
        self.assertEqual(
            ResponsePolicyConfig.from_dict(
                {"mode": "silent_same_area_observable_success", "concise_success": "OK."}
            ).mode,
            "silent_same_area_observable_success",
        )
        self.assertEqual(ResponsePolicyConfig.from_dict().mode, "verbose")
        with self.assertRaises(ValueError):
            ResponsePolicyConfig.from_dict({"mode": "ask_the_model"})

    def test_policy_is_deterministic_and_does_not_call_services(self) -> None:
        response = _apply_response()
        decision = summarize_execution(response)
        summary, evidence = evaluate_response_policy(
            config=QUIET,
            context=ResponsePolicyContext(
                satellite_area_provider=lambda _turn: "test_area",
                entity_facts_provider=_facts().get,
            ),
            turn=_turn("unused", satellite="satellite.test"),
            action="apply",
            response=response,
            decision=type(
                "Decision",
                (),
                {"execution_owner": "custom"},
            )(),
        )
        self.assertEqual(summary, "silent_same_area_observable_success")
        self.assertTrue(evidence["eligible"])
        self.assertTrue(decision.succeeded)


class Stage4ROwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_command_disarms_pending_context(self) -> None:
        _, router = _router(_config())
        turn = _turn("What lighting effects are available for Test Area?", satellite="satellite.test")
        discovery = await router.handle(turn)
        self.assertTrue((await router.sessions.get(turn)).pending_choices)

        native = await router.handle(
            _turn("turn on the test lamp", satellite="satellite.test")
        )
        self.assertEqual(native.execution_owner, "native")
        self.assertEqual(native.script_calls, ())
        session = await router.sessions.get(turn)
        self.assertFalse(session.awaiting_followup)
        self.assertIsNone(session.single_use_token)

    async def test_agent_owned_native_delegation_is_not_custom_quiet(self) -> None:
        _, router = _router(_config(policy=QUIET))
        decision = await router.handle(
            _turn("turn on the test lamp", satellite="satellite.test", continuation=True)
        )
        self.assertEqual(decision.route, "delegated_native")
        self.assertEqual(decision.execution_owner, "native")
        self.assertEqual(decision.speech, "")
        self.assertEqual(decision.response_mode, "verbose")
        self.assertEqual(decision.response_policy_evidence, {})

    async def test_terminal_authorization_denial_survives_continuation(self) -> None:
        outside = TargetContext(
            entity_id="light.test_outside",
            friendly_name="Outside Light",
            source="configured",
            original_text="Outside Room",
        )
        _, router = _router(_config(policy=QUIET, known_targets={"Outside Room": outside}))
        decision = await router.handle(
            _turn(
                "Set the effect for Outside Room to Forest.",
                satellite="satellite.test",
                continuation=True,
            )
        )
        self.assertEqual(decision.route, "refuse")
        self.assertEqual(decision.execution_owner, "none")
        self.assertTrue(decision.speech)
        self.assertEqual(decision.response_mode, "verbose")
        self.assertIn("target is outside script authorization", decision.notes)

    async def test_conversation_id_alone_does_not_share_context(self) -> None:
        _, router = _router(_config())
        first = _turn(
            "What lighting effects are available for Test Area?",
            satellite="satellite.one",
            conversation_id="shared-conversation",
        )
        await router.handle(first)
        second = _turn(
            "one",
            satellite="satellite.two",
            conversation_id="shared-conversation",
        )
        decision = await router.handle(second)
        self.assertEqual(decision.route, "clarify")
        self.assertEqual(decision.script_calls, ())


if __name__ == "__main__":
    unittest.main()
