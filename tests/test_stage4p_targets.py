"""Generalized Stage 4P regressions using only synthetic entities and rooms.

No household name, label, sentence pattern, effect list or script endpoint from
a real installation appears here. Every fact is supplied to the portable
catalog by a test adapter.
"""

from __future__ import annotations

import unittest

from custom_components.nibbler.core.models import (
    AuthorizationBoundary,
    ScriptResponse,
    TargetContext,
)
from custom_components.nibbler.core.responses import summarize_execution
from custom_components.nibbler.core.targets import TargetCatalog
from dataclasses import replace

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


def _facts() -> dict[str, dict[str, object]]:
    return {
        "light.test_one": {
            "entity_id": "light.test_one",
            "friendly_name": "First Light",
            "exposed": True,
            "available": True,
            "effect_list": EFFECTS,
            "members": (),
            "area_id": "test_area",
        },
        "light.test_two": {
            "entity_id": "light.test_two",
            "friendly_name": "Second Light",
            "exposed": True,
            "available": True,
            "effect_list": EFFECTS,
            "members": (),
            "area_id": "test_area",
        },
        "light.test_hidden": {
            "entity_id": "light.test_hidden",
            "friendly_name": "Hidden Light",
            "exposed": False,
            "available": True,
            "effect_list": EFFECTS,
            "members": (),
            "area_id": "test_area",
        },
        "light.test_group": {
            "entity_id": "light.test_group",
            "friendly_name": "Test Group",
            "exposed": True,
            "available": True,
            "effect_list": (),
            "members": ("light.test_one", "light.test_two"),
            "area_id": "test_area",
        },
    }


def _turn(text: str, *, satellite: bool = False) -> TurnInput:
    return TurnInput(
        text=text,
        conversation_id="conversation-stage4p",
        origin=Origin("anonymous" if satellite else "user", None if satellite else "test-user"),
        satellite_id="satellite.test" if satellite else None,
    )


def _config(
    *,
    facts: dict[str, dict[str, object]] | None = None,
    authorized: AuthorizationBoundary = AUTH,
    policy=None,
    known_targets: dict[str, TargetContext] | None = None,
) -> RouterConfig:
    values = facts if facts is not None else _facts()
    policy = policy or (lambda: authorized)
    return RouterConfig(
        configured_authorization=authorized,
        script_enforced_authorization=authorized,
        policy_provider=policy,
        label_provider={authorized.source_id: authorized.entity_ids}.get,
        known_targets=known_targets or {},
        effects=EFFECTS,
        live_effects=EFFECTS,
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


def _router(config: RouterConfig, apply_response: ScriptResponse | None = None):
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
    return hass, Router(hass, config, handoff_transports=[])


class Stage4PResolutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_effect_phrase_uses_satellite_room_context(self) -> None:
        hass, router = _router(_config())
        decision = await router.handle(_turn("Set the lights to Forest.", satellite=True))

        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(len(hass.services.calls), 1)
        self.assertEqual(hass.services.calls[0].target, {"entity_id": "area:test_area"})
        self.assertEqual(router.ollama.recorded(), ())
        self.assertIn("Forest effect on Test Area", decision.speech)
        self.assertIn("2 of 2 targets accepted", decision.speech)
        self.assertIn("Physical state was not verified", decision.speech)
        self.assertNotIn("Unauthorized", decision.speech)

    async def test_explicit_unexposed_target_is_classified_as_unexposed(self) -> None:
        hass, router = _router(_config())
        decision = await router.handle(_turn("Set the effect on Hidden Light to Forest."))

        self.assertEqual(decision.route, "refuse")
        self.assertEqual(decision.execution_owner, "none")
        self.assertEqual(list(hass.services.calls), [])
        self.assertIn("target is not exposed to conversation", decision.notes)

    async def test_group_selector_expands_eligible_physical_members(self) -> None:
        hass, router = _router(_config())
        decision = await router.handle(_turn("Set the lights for Test Group to Forest."))

        self.assertEqual(decision.route, "deterministic_apply")
        self.assertEqual(hass.services.calls[0].target, {"entity_id": "group:light.test_group"})
        self.assertIn("2 of 2 targets accepted", decision.speech)

    async def test_unauthorized_explicit_light_refuses_before_execution(self) -> None:
        outside = TargetContext(
            entity_id="light.test_outside",
            friendly_name="Outside Light",
            source="configured",
            original_text="Outside Room",
        )
        hass, router = _router(_config(known_targets={"Outside Room": outside}))
        decision = await router.handle(_turn("Set the effect for Outside Room to Forest."))

        self.assertEqual(decision.route, "refuse")
        self.assertEqual(list(hass.services.calls), [])
        self.assertIn("target is outside script authorization", decision.notes)

    async def test_no_satellite_or_explicit_target_requests_clarification(self) -> None:
        hass, router = _router(_config())
        decision = await router.handle(_turn("Set the light effects to Forest."))

        self.assertEqual(decision.route, "clarify")
        self.assertEqual(list(hass.services.calls), [])
        self.assertIn("Which room or light", decision.speech)
        self.assertNotIn("accepted", decision.speech)

    async def test_zero_tool_call_failure_is_not_reported_as_success(self) -> None:
        response = ScriptResponse(status="unavailable", message="script unavailable")
        hass, router = _router(_config(), response)
        decision = await router.handle(_turn("Set the lights to Forest.", satellite=True))

        self.assertEqual(decision.route, "refuse")
        self.assertEqual(decision.execution_owner, "none")
        self.assertEqual(router.ollama.recorded(), ())
        self.assertNotIn("accepted", decision.speech)
        self.assertEqual(len(hass.services.calls), 1)

    async def test_script_ok_with_only_skipped_rows_refuses(self) -> None:
        response = ScriptResponse(
            status="ok",
            data={
                "results": [
                    {"friendly_name": "Hidden Light", "status": "missing_label"},
                ],
                "resolved_effect": "Forest",
                "target": "Test Area",
                "physical_state_verified": False,
            },
        )
        hass, router = _router(_config(), response)
        decision = await router.handle(_turn("Set the lights to Forest.", satellite=True))

        self.assertEqual(decision.route, "refuse")
        self.assertEqual(decision.execution_owner, "none")
        self.assertIn("0 of 1 targets accepted", decision.speech)
        self.assertIn("Unauthorized: Hidden Light", decision.speech)

    async def test_native_command_disarms_pending_context(self) -> None:
        hass, router = _router(_config())
        turn = _turn("What effects are available for Test Area?")
        discovery = await router.handle(turn)
        self.assertEqual(discovery.route, "deterministic_discover")

        session = await router.sessions.get(turn)
        self.assertTrue(session.pending_choices)

        native = await router.handle(replace(turn, text="Can you turn off the main light?"))
        self.assertEqual(native.route, "pass_to_pipeline")
        self.assertEqual(native.execution_owner, "native")
        session = await router.sessions.get(turn)
        self.assertFalse(session.awaiting_followup)
        self.assertIsNone(session.single_use_token)
        self.assertFalse(any(call.service == "test_light_effect_apply" for call in hass.services.calls))

    async def test_fresh_target_supersedes_pending_choice(self) -> None:
        hass, router = _router(_config())
        intro = _turn("What effects are available for Test Area?")
        self.assertEqual((await router.handle(intro)).route, "deterministic_discover")
        self.assertIsNotNone((await router.sessions.get(intro)).single_use_token)

        follow = replace(
            _turn("Set the lights to Forest."), satellite_id="satellite.test"
        )
        decision = await router.handle(follow)
        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(hass.services.calls[0].target, {"entity_id": "area:test_area"})
        self.assertIsNone((await router.sessions.get(follow)).single_use_token)

    async def test_live_capability_is_rechecked_immediately_before_execution(self) -> None:
        state = {"effects": EFFECTS}
        config = _config()
        config.live_effect_provider = lambda entity_id: state["effects"]
        hass, router = _router(config)
        first = await router.handle(_turn("Set the lights for Test Group to Forest."))
        self.assertEqual(first.execution_owner, "custom")
        self.assertEqual(len(hass.services.calls), 1)

        state["effects"] = ("Aurora",)
        second = await router.handle(_turn("Set the lights for Test Group to Forest."))
        self.assertEqual(second.route, "refuse")
        self.assertEqual(len(hass.services.calls), 1)
        self.assertIn("effect is no longer available on the live light", second.notes)

    async def test_authorization_is_rechecked_immediately_before_execution(self) -> None:
        state = {"policy": AUTH}
        hass, router = _router(_config(policy=lambda: state["policy"]))
        first = await router.handle(_turn("Set the lights for Test Group to Forest."))
        self.assertEqual(first.execution_owner, "custom")
        self.assertEqual(len(hass.services.calls), 1)

        state["policy"] = AuthorizationBoundary(
            source_type="label",
            source_id="label.test_changed",
            entity_ids=frozenset({"light.test_one", "light.test_two", "light.test_hidden"}),
        )
        second = await router.handle(_turn("Set the lights for Test Group to Forest."))
        self.assertEqual(second.route, "refuse")
        self.assertEqual(len(hass.services.calls), 1)
        self.assertIn("live policy or label membership unverified", second.notes)


class Stage4PResponseTests(unittest.TestCase):
    def test_result_rows_drive_partial_success_speech(self) -> None:
        response = ScriptResponse(
            status="partial",
            message="partial completion",
            data={
                "results": [
                    {"friendly_name": "First Light", "outcome": "service_accepted"},
                    {"friendly_name": "Second Light", "outcome": "ok"},
                    {"friendly_name": "Hidden Light", "outcome": "missing_label"},
                    {"friendly_name": "Third Light", "outcome": "unavailable"},
                    {"friendly_name": "Fourth Light", "outcome": "unsupported"},
                ],
                "resolved_effect": "Forest",
                "target": "Test Area",
                "physical_state_verified": False,
            },
        )
        summary = summarize_execution(response)
        speech = summary.speech()

        self.assertTrue(summary.succeeded)
        self.assertEqual(summary.accepted, ("First Light", "Second Light"))
        self.assertIn("Forest effect on Test Area: 2 of 5 targets accepted", speech)
        self.assertIn("Accepted: First Light, Second Light", speech)
        self.assertIn("Unauthorized: Hidden Light", speech)
        self.assertIn("Unavailable: Third Light", speech)
        self.assertIn("Unsupported: Fourth Light", speech)
        self.assertIn("Physical state was not verified", speech)
        self.assertNotIn("Done", speech)

    def test_unaccepted_rows_are_not_success(self) -> None:
        response = ScriptResponse(
            status="ok",
            data={
                "counts": {"service_accepted": 0, "missing_label": 1},
                "physical_state_verified": False,
            },
        )
        summary = summarize_execution(response)
        self.assertFalse(summary.succeeded)
        self.assertIn("0 of 1 targets accepted", summary.speech())

    def test_top_level_counts_are_read_without_inventing_names(self) -> None:
        response = ScriptResponse(
            status="partial",
            data={"service_accepted": 3, "unauthorized": 1, "physical_state_verified": False},
        )
        summary = summarize_execution(response)
        self.assertEqual(summary.total, 4)
        self.assertEqual(len(summary.accepted), 3)
        self.assertIn("3 of 4 targets accepted", summary.speech())

    def test_excluded_rows_are_not_reported_as_unauthorized(self) -> None:
        response = ScriptResponse(
            status="partial",
            data={
                "results": [
                    {"friendly_name": "First Light", "status": "service_accepted"},
                    {"friendly_name": "Hidden Light", "status": "excluded"},
                ],
                "physical_state_verified": False,
            },
        )
        summary = summarize_execution(response)
        self.assertIn("Excluded: Hidden Light", summary.speech())
        self.assertNotIn("Unauthorized:", summary.speech())


class Stage4PCatalogTests(unittest.TestCase):
    def _catalog(self, facts=None, authorized=AUTH):
        values = facts or _facts()
        return TargetCatalog(
            known_targets={},
            authorized=authorized.entity_ids,
            discovery_authorized=authorized.entity_ids,
            entity_facts=values.get,
            entity_ids=lambda: tuple(values),
            area_entities=lambda _area: tuple(values),
            area_name=lambda area: "Test Area" if area == "test_area" else None,
            satellite_area=lambda turn: "test_area",
        )

    def test_implicit_area_excludes_unexposed_members(self) -> None:
        selection = self._catalog().resolve(
            turn=_turn("Set the lights to Forest."), text=None,
            action="apply", source="satellite", implicit_area=True,
        )
        status = {member.entity_id: member.status for member in selection.members}
        self.assertEqual(selection.status, "ok")
        self.assertEqual(selection.canonical, "area:test_area")
        self.assertEqual(status.get("light.test_hidden"), "excluded")
        self.assertEqual(status.get("light.test_one"), "eligible")

    def test_explicit_unexposed_member_is_not_unauthorized(self) -> None:
        selection = self._catalog().resolve(
            turn=_turn("Set the effect on Hidden Light to Forest."),
            text="hidden light", action="apply", source="explicit",
        )
        self.assertEqual(selection.status, "refuse")
        self.assertEqual(selection.members[0].status, "unexposed")
        self.assertEqual(selection.reason, "target is not exposed to conversation")

    def test_explicit_area_still_resolves_when_all_members_are_unexposed(self) -> None:
        facts = {
            "light.test_hidden": {
                "entity_id": "light.test_hidden",
                "friendly_name": "Hidden Light",
                "exposed": False,
                "available": True,
                "effect_list": EFFECTS,
                "members": (),
                "area_id": "test_area",
            }
        }
        selection = self._catalog(facts=facts).resolve(
            turn=_turn("Set the lights for Test Area to Forest."),
            text="test area", action="apply", source="explicit", implicit_area=False,
        )
        self.assertEqual(selection.status, "refuse")
        self.assertEqual(selection.canonical, "area:test_area")
        status = {member.entity_id: member.status for member in selection.members}
        self.assertEqual(status.get("light.test_hidden"), "unexposed")

    def test_unauthorized_unavailable_and_unsupported_are_distinct(self) -> None:
        reduced = AuthorizationBoundary(
            source_type="label",
            source_id="label.test_authorized",
            entity_ids=frozenset({"light.test_one", "light.test_hidden"}),
        )
        selection = self._catalog(authorized=reduced).resolve(
            turn=_turn("Set the lights to Forest."), text=None,
            action="apply", source="satellite", implicit_area=True,
        )
        status = {member.entity_id: member.status for member in selection.members}
        self.assertEqual(status.get("light.test_two"), "unauthorized")

        facts = _facts()
        facts["light.test_one"]["available"] = False
        selection = self._catalog(facts=facts).resolve(
            turn=_turn("Set the lights to Forest."), text=None,
            action="apply", source="satellite", implicit_area=True,
        )
        status = {member.entity_id: member.status for member in selection.members}
        self.assertEqual(status.get("light.test_one"), "unavailable")

        catalog = self._catalog()
        selection = catalog.resolve(
            turn=_turn("Set the lights for Test Group to Forest."),
            text="test group", action="apply", source="explicit",
        )
        filtered = TargetCatalog.apply_effect_support(selection, facts.get, "Missing")
        status = {member.entity_id: member.status for member in filtered.members}
        self.assertEqual(filtered.status, "refuse")
        self.assertEqual(status.get("light.test_one"), "unsupported")

    def test_exact_supported_value_beats_inferred_equivalent(self) -> None:
        # No alias table is used: the exact names come from the supplied live
        # capability facts and the turn text.
        config = _config()
        config.effects = ("Forest", "Forest Haze")
        config.live_effects = ("Forest", "Forest Haze")
        config.entity_facts_provider = lambda entity_id: {
            "entity_id": entity_id,
            "friendly_name": entity_id,
            "exposed": True,
            "available": True,
            "effect_list": ("Forest", "Forest Haze"),
            "members": (),
            "area_id": "test_area",
        }
        hass, router = _router(config)
        turn = _turn("Set the lights to Forest.", satellite=True)

        import asyncio

        decision = asyncio.run(router.handle(turn))
        self.assertEqual(decision.execution_owner, "custom")
        self.assertEqual(hass.services.calls[0].data, {"effect": "Forest"})
