"""Explicit Stage 4M required-case coverage.

Each required case is named in a test method. The fixtures are the same
synthetic fixtures used by ``python3 -m harness.replay``; no live Home
Assistant, pipeline, satellite, script or Ollama endpoint is involved.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest

from harness.fake_hass import FakeHass
from harness.handoff import MemoryHandoffTransport
from harness.models import (
    Choice,
    EffectContext,
    HandoffEnvelope,
    Origin,
    SessionRecord,
    TargetContext,
    TurnInput,
)
from harness.replay import ReplayResult, run_directory, run_fixture
from harness.router import Router, RouterConfig
from harness.session import SessionStore
from harness.stage4j import Stage4JOutcomeSimulator
from harness.telemetry import TelemetryClock

FIXTURES = Path(__file__).parents[1] / "harness" / "fixtures"


def _stamp(seconds: int) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _target(entity_id: str = "light.test_light") -> TargetContext:
    return TargetContext(
        entity_id=entity_id,
        friendly_name="Test Room Light",
        source="stage4j",
        original_text="Test Room",
    )


def _session(result: ReplayResult) -> dict:
    return result.session or {}


def _last_target_entity(result: ReplayResult) -> str | None:
    target = _session(result).get("last_target")
    return target["entity_id"] if target else None


def _last_effect_key(result: ReplayResult) -> str | None:
    effect = _session(result).get("last_effect")
    return effect["resolved_effect"] if effect else None


def _pending_count(result: ReplayResult) -> int:
    return len(_session(result).get("pending_choices", []))


def _processed_count(result: ReplayResult) -> int:
    return len(_session(result).get("processed_events", []))


class Stage4MRequiredCaseTests(unittest.TestCase):
    def _result(self, filename: str) -> ReplayResult:
        return asyncio.run(run_fixture(FIXTURES / filename))

    def _assert_pass(self, filename: str) -> ReplayResult:
        result = self._result(filename)
        self.assertTrue(result.passed, f"{filename}: {', '.join(result.failures)}")
        return result

    def test_successful_stage4j_command_seeds_the_correct_session(self) -> None:
        result = self._assert_pass("12_stage4j_command_seed.json")
        self.assertEqual(result.decision["execution_owner"], "native")
        self.assertEqual(result.decision["script_calls"], [])
        self.assertEqual(_last_target_entity(result), "light.test_light")
        self.assertEqual(_last_effect_key(result), "aurora")
        self.assertEqual(_session(result)["last_event_id"], "evt-test-012")

    def test_stage4j_clarification_seeds_ordered_pending_choices(self) -> None:
        self._assert_pass("13_stage4j_clarification_order.json")

        turn = TurnInput(
            text="What lighting effects are available?",
            conversation_id="conv-order-test",
            origin=Origin("user", "user-a"),
        )
        choices = (
            Choice(index=1, label="Volcano", effect_key="volcano"),
            Choice(index=2, label="Aurora", effect_key="aurora"),
            Choice(index=3, label="Forest", effect_key="forest"),
        )
        transport = MemoryHandoffTransport()
        simulator = Stage4JOutcomeSimulator(transport)
        envelope = asyncio.run(
            simulator.emit_clarification(
                turn, _target(), choices, prompt_text="Choose one?"
            )
        )
        session = asyncio.run(SessionStore().apply_handoff(turn, envelope))
        self.assertIsNotNone(session)
        self.assertEqual(
            [choice.label for choice in session.pending_choices],
            ["Volcano", "Aurora", "Forest"],
        )
        self.assertEqual(
            [choice.effect_key for choice in session.pending_choices],
            ["volcano", "aurora", "forest"],
        )

    def test_stage4j_refusal_invalidates_actionable_context(self) -> None:
        result = self._assert_pass("14_stage4j_refusal_invalidates.json")
        self.assertIsNone(_last_target_entity(result))
        self.assertIsNone(_last_effect_key(result))
        self.assertEqual(_pending_count(result), 0)
        self.assertEqual(_session(result)["refusal_memory"], "script_unauthorized")
        self.assertEqual(result.decision["script_calls"], [])

    def test_missing_duplicate_or_mismatched_handoff_events(self) -> None:
        missing = self._assert_pass("15_missing_handoff_event.json")
        duplicate = self._assert_pass("16_duplicate_handoff_event.json")
        mismatched = self._assert_pass("17_mismatched_handoff_event.json")
        dropped = self._assert_pass("18_dropped_handoff_event.json")

        self.assertEqual(_pending_count(missing), 0)
        self.assertEqual(_processed_count(duplicate), 1)
        self.assertEqual(len(duplicate.decision["script_calls"]), 1)
        self.assertIsNone(_last_target_entity(mismatched))
        self.assertIn("handoff_mismatch", mismatched.decision["notes"])
        self.assertEqual(_processed_count(dropped), 0)

    def test_normal_pipeline_routing_versus_agent_owned_continuation(self) -> None:
        pipeline = self._assert_pass("19_pipeline_native_pass.json")
        agent_owned = self._assert_pass("21_agent_owned_native_delegate.json")

        self.assertEqual(pipeline.decision["route"], "pass_to_pipeline")
        self.assertEqual(pipeline.decision["execution_owner"], "native")
        self.assertEqual(agent_owned.decision["route"], "delegated_native")
        self.assertEqual(agent_owned.decision["execution_owner"], "native")
        self.assertTrue(agent_owned.decision["agent_owned_continuation"])
        self.assertEqual(agent_owned.decision["script_calls"], [])

    def test_direct_conversation_api_calls_versus_pipeline_calls(self) -> None:
        pipeline = self._assert_pass("19_pipeline_native_pass.json")
        direct = self._assert_pass("20_direct_conversation_native.json")

        self.assertIn("invocation:pipeline", pipeline.decision["telemetry"]["events"])
        self.assertIn(
            "invocation:direct_conversation", direct.decision["telemetry"]["events"]
        )
        self.assertIn(
            "handoff_skipped:direct_conversation",
            direct.decision["telemetry"]["events"],
        )
        self.assertEqual(direct.decision["execution_owner"], "none")

    def test_unrelated_native_commands_during_pending_clarification(self) -> None:
        result = self._assert_pass("25_native_during_pending_clarification.json")
        self.assertEqual(result.decision["route"], "pass_to_pipeline")
        self.assertEqual(result.decision["execution_owner"], "native")
        self.assertEqual(result.decision["script_calls"], [])
        self.assertEqual(_pending_count(result), 2)

    def test_native_and_custom_paths_cannot_both_execute_the_same_request(self) -> None:
        results = asyncio.run(run_directory(FIXTURES))
        for result in results:
            decision = result.decision
            owner = decision["execution_owner"]
            self.assertIn(owner, ("none", "native", "custom"), result.name)
            if owner == "native":
                self.assertIn(
                    decision["route"], ("pass_to_pipeline", "delegated_native"), result.name
                )
                self.assertEqual(decision["script_calls"], [], result.name)
            if owner == "custom":
                self.assertIn(
                    decision["route"],
                    ("deterministic_apply", "deterministic_followup", "ollama_followup"),
                    result.name,
                )
                self.assertNotIn(
                    decision["route"], ("pass_to_pipeline", "delegated_native"), result.name
                )

    def test_concurrent_session_and_origin_isolation(self) -> None:
        async def _run() -> None:
            store = SessionStore()
            first = TurnInput(
                text="Command accepted",
                conversation_id="conv-concurrent",
                origin=Origin("user", "user-a"),
            )
            second = TurnInput(
                text="Command accepted",
                conversation_id="conv-concurrent",
                origin=Origin("user", "user-b"),
            )
            envelope = HandoffEnvelope(
                kind="command",
                event_id="evt-concurrent",
                conversation_id=first.conversation_id,
                origin_key=first.origin.key,
                prompt_text="Command accepted.",
                target=_target(),
                accepted_effect=EffectContext(
                    requested_text="Aurora",
                    resolved_effect="aurora",
                    match_type="stage4j_script",
                ),
                created_at=_stamp(-1),
                expires_at=_stamp(60),
            )
            seeded = await store.apply_handoff(first, envelope)
            self.assertIsNotNone(seeded)
            other = await store.get_or_create(second)

            self.assertEqual(seeded.last_target.entity_id, "light.test_light")
            self.assertIsNone(other.last_target)
            self.assertIsNone(other.last_effect)
            self.assertEqual(other.processed_events, ())
            self.assertNotEqual(seeded.key, other.key)

        asyncio.run(_run())

    def test_expired_context_and_restart_behavior(self) -> None:
        expired = self._assert_pass("22_expired_handoff.json")
        restarted = self._assert_pass("23_restart_without_session.json")
        self.assertEqual(_processed_count(expired), 0)
        self.assertEqual(_pending_count(restarted), 0)
        self.assertEqual(restarted.decision["script_calls"], [])

    def test_handoff_cannot_authorize_a_device_action(self) -> None:
        result = self._assert_pass("24_handoff_cannot_authorize.json")
        self.assertEqual(result.decision["route"], "refuse")
        self.assertEqual(result.decision["execution_owner"], "none")
        self.assertEqual(result.decision["script_calls"], [])
        self.assertEqual(
            _session(result)["refusal_memory"], "target is outside script authorization"
        )

    def test_handoff_does_not_reserve_continuation_or_parse_assistant_text(self) -> None:
        result = self._assert_pass("12_stage4j_command_seed.json")
        self.assertIsNotNone(_last_target_entity(result))
        self.assertFalse(result.decision["continue_conversation"])
        self.assertFalse(result.decision["agent_owned_continuation"])

        source = (FIXTURES.parents[1] / "harness" / "router.py").read_text(encoding="utf-8")
        self.assertNotIn("ChatLogMarkerTransport", source)
        self.assertNotIn("assistant_contents", source)

    def test_routing_and_latency_telemetry_uses_injected_clock(self) -> None:
        fixture = json.loads(
            (FIXTURES / "19_pipeline_native_pass.json").read_text(encoding="utf-8")
        )
        config = RouterConfig.from_dict(fixture["config"])
        turn = TurnInput.from_dict(fixture["turn"])
        ticks = iter(range(1_000_000, 100_000_000, 1_000_000))
        clock = TelemetryClock(provider=lambda: next(ticks))

        router = Router(FakeHass(), config, handoff_transports=[], telemetry_clock=clock)
        decision = asyncio.run(router.handle(turn))
        telemetry = decision.telemetry.to_dict()

        self.assertIn("route_total", {span["name"] for span in telemetry["spans"]})
        self.assertIn("match", {span["name"] for span in telemetry["spans"]})
        self.assertIn("invocation:pipeline", telemetry["events"])
        self.assertGreater(telemetry["total_ms"], 0)
        self.assertLessEqual(len(telemetry["events"]), 32)


if __name__ == "__main__":
    unittest.main()
