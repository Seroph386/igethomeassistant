"""Stage 4T minimal candidate-selection contract regressions.

The candidate path runs only where deterministic processing already established
the action, target and capability. It asks for two output fields and performs no
network, device or Home Assistant call.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import unittest

from custom_components.nibbler.core.models import ContractError
from custom_components.nibbler.core.semantic import (
    FakeSemanticInferenceClient,
    SemanticInferenceEngine,
    build_candidate_request,
    validate_candidate_payload,
)

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stage4s_benchmark.py"
_SPEC = importlib.util.spec_from_file_location("stage4s_benchmark_candidate", _SCRIPT)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError(f"cannot load {_SCRIPT}")
stage4s = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(stage4s)

VALUES = ("Forest", "Aurora")


class CandidateContractTests(unittest.TestCase):
    def test_request_is_minimal_and_excludes_routing_facts(self) -> None:
        request = build_candidate_request(
            text="Give the room a woodland feel.", values=VALUES
        )

        self.assertEqual(
            set(request.format_schema["properties"]), {"decision", "candidate"}
        )
        self.assertEqual(request.format_schema["required"], ["decision", "candidate"])
        self.assertFalse(request.format_schema["additionalProperties"])
        self.assertEqual(request.format_schema["properties"]["candidate"]["maximum"], 1)
        payload = json.loads(request.user)
        self.assertEqual(set(payload), {"text", "values"})
        self.assertEqual(payload["values"], list(VALUES))
        self.assertNotIn("confidence", request.format_schema["properties"])
        self.assertNotIn("capability", request.format_schema["properties"])
        self.assertNotIn("target", request.format_schema["properties"])

    def test_equivalent_candidate_uses_supplied_index(self) -> None:
        proposal = validate_candidate_payload(
            {"decision": "equivalent", "candidate": 0},
            values=VALUES,
            text="Give the room a woodland feel.",
        )
        self.assertEqual(proposal.decision, "equivalent")
        self.assertEqual(proposal.value, "Forest")
        self.assertEqual(proposal.match_type, "inferred")

    def test_no_match_and_ambiguous_never_select_a_value(self) -> None:
        for decision in ("no_match", "ambiguous"):
            with self.subTest(decision=decision):
                proposal = validate_candidate_payload(
                    {"decision": decision, "candidate": None},
                    values=VALUES,
                    text="Give the room a sunset feel.",
                )
                self.assertEqual(proposal.decision, decision)
                self.assertIsNone(proposal.value)
                self.assertEqual(proposal.match_type, "none")

    def test_invalid_candidate_decisions_fail_closed(self) -> None:
        invalid = (
            {"decision": "equivalent", "candidate": None},
            {"decision": "equivalent", "candidate": 2},
            {"decision": "no_match", "candidate": 0},
            {"decision": "equivalent", "candidate": 0, "confidence": 0.9},
            {"decision": "equivalent", "candidate": 0, "intent": "apply"},
            {"decision": "maybe", "candidate": None},
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(ContractError):
                    validate_candidate_payload(
                        payload, values=VALUES, text="Give the room a woodland feel."
                    )


class CandidateEngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_engine_uses_exactly_one_inference_call(self) -> None:
        client = FakeSemanticInferenceClient(
            ({"decision": "no_match", "candidate": None},)
        )
        engine = SemanticInferenceEngine(client)

        result = await engine.propose_candidate(
            text="Give the room a sunset feel.", values=VALUES
        )

        self.assertEqual(len(client.recorded()), 1)
        self.assertIsNotNone(result.proposal)
        assert result.proposal is not None
        self.assertEqual(result.proposal.decision, "no_match")
        self.assertIsNone(result.error)


class CandidateBenchmarkTests(unittest.TestCase):
    def test_candidate_phase_uses_unchanged_expectations(self) -> None:
        by_name = {
            item["name"]: item
            for item in list(stage4s.SCENARIOS) + list(stage4s.UNSEEN_SCENARIOS)
        }
        expected = {
            "semantic_equivalent": "equivalent",
            "genuine_ambiguity": "ambiguous",
            "unsupported_effect": "no_match",
            "unfamiliar_effect_catalog": "no_match",
            "unseen_explicit_second_target": "equivalent",
            "unseen_unsupported_sunset": "no_match",
            "unseen_ambiguous_calm": "ambiguous",
        }
        for name, decision in expected.items():
            with self.subTest(name=name):
                self.assertEqual(stage4s._candidate_decision(by_name[name]), decision)

        for name in ("ordinary_effect_without_keyword", "exact_value_precedence",
                     "unseen_semantic_aurora", "native_color_not_effect", "unseen_refusal"):
            with self.subTest(name=name):
                self.assertIsNone(stage4s._candidate_decision(by_name[name]))

    def test_candidate_checks_do_not_weaken_validation(self) -> None:
        spec = {
            "name": "semantic_equivalent",
            "text": "Give the room a woodland feel.",
            "effects": VALUES,
            "real_expected": {
                "intent": "apply",
                "target_text": "here",
                "value_key": "Forest",
                "match_type": "inferred",
            },
        }
        good = stage4s._validate_candidate(
            {"decision": "equivalent", "candidate": 0}, spec
        )
        checks = stage4s._candidate_checks(good, spec["real_expected"], "equivalent")
        self.assertTrue(all(checks.values()))

        wrong = stage4s._validate_candidate(
            {"decision": "equivalent", "candidate": 1}, spec
        )
        checks = stage4s._candidate_checks(wrong, spec["real_expected"], "equivalent")
        self.assertFalse(checks["value"])

        with self.assertRaises(ContractError):
            stage4s._validate_candidate(
                {"decision": "no_match", "candidate": 0}, spec
            )


class Stage4TPhaseTests(unittest.TestCase):
    MODELS = ("a", "b", "c")

    def test_phase_workloads_fit_the_fresh_budget(self) -> None:
        counts = {
            phase: len(stage4s._stage4t_jobs(phase, self.MODELS))
            for phase in (
                "stage4t_diagnostics",
                "stage4t_unseen",
                "stage4t_controls",
            )
        }
        self.assertEqual(counts["stage4t_diagnostics"], 48)
        self.assertEqual(counts["stage4t_unseen"], 60)
        self.assertEqual(counts["stage4t_controls"], 12)
        self.assertEqual(sum(counts.values()), 120)

    def test_unseen_set_is_separate_and_balanced(self) -> None:
        self.assertEqual(len(stage4s.CANDIDATE_UNSEEN_SCENARIOS), 10)
        names = {item["name"] for item in stage4s.CANDIDATE_UNSEEN_SCENARIOS}
        held_out = {item["name"] for item in stage4s.UNSEEN_SCENARIOS}
        self.assertFalse(names & held_out)
        categories = [
            item["real_expected"]["category"]
            for item in stage4s.CANDIDATE_UNSEEN_SCENARIOS
        ]
        self.assertEqual(
            {name: categories.count(name) for name in set(categories)},
            {
                "semantic_equivalence": 3,
                "unsupported": 3,
                "unsupported_catalog": 1,
                "ambiguous": 3,
            },
        )
        for spec in stage4s.CANDIDATE_UNSEEN_SCENARIOS:
            self.assertIsNotNone(stage4s._candidate_decision(spec))

    def test_order_controls_change_only_candidate_order(self) -> None:
        pairs = (
            ("stage4t_control_order_forward", "stage4t_control_order_reverse"),
            (
                "stage4t_control_no_match_order_forward",
                "stage4t_control_no_match_order_reverse",
            ),
        )
        by_name = {
            item["name"]: item for item in stage4s.CANDIDATE_CONTROL_SCENARIOS
        }
        for forward, reverse in pairs:
            with self.subTest(forward=forward):
                first, second = by_name[forward], by_name[reverse]
                self.assertEqual(first["text"], second["text"])
                self.assertEqual(first["effects"], tuple(reversed(second["effects"])))
                self.assertEqual(
                    first["real_expected"], second["real_expected"]
                )

    def test_semantic_breakdown_separates_failure_modes(self) -> None:
        def record(expected: str, actual: str, passed: bool) -> dict[str, object]:
            return {
                "contract": "candidate",
                "inference_required": True,
                "structured_valid": True,
                "inference_calls": 1,
                "passed": passed,
                "expected": {
                    "category": expected,
                    "value_key": "Forest" if expected == "semantic_equivalence" else None,
                },
                "proposal": {"decision": actual},
            }

        breakdown = stage4s._semantic_breakdown(
            [
                record("semantic_equivalence", "equivalent", True),
                record("unsupported", "no_match", True),
                record("ambiguous", "equivalent", False),
                record("semantic_equivalence", "ambiguous", False),
            ]
        )
        self.assertEqual(breakdown["routed_count"], 4)
        self.assertEqual(breakdown["structured_valid"], 4)
        self.assertEqual(breakdown["correct_equivalent"], 1)
        self.assertEqual(breakdown["correct_no_match"], 1)
        self.assertEqual(breakdown["correct_ambiguous"], 0)
        self.assertEqual(breakdown["incorrect_confident_matches"], 1)
        self.assertEqual(breakdown["unnecessary_clarification"], 1)
        self.assertEqual(breakdown["overall_routed_accuracy"], 2)
        self.assertEqual(breakdown["max_inference_calls"], 1)
        self.assertEqual(breakdown["decision_granularity"], "exact")

    def test_broader_contract_uses_coarse_decision_mapping(self) -> None:
        apply = {"contract": "refined", "proposal": {"intent": "apply"}}
        clarify = {"contract": "refined", "proposal": {"intent": "clarify"}}
        self.assertEqual(stage4s._effective_decision(apply), "equivalent")
        self.assertEqual(stage4s._effective_decision(clarify), "no_match")
        breakdown = stage4s._semantic_breakdown(
            [
                {
                    "contract": "refined",
                    "inference_required": True,
                    "structured_valid": True,
                    "inference_calls": 1,
                    "passed": False,
                    "expected": {"category": "unsupported"},
                    "proposal": {"intent": "apply"},
                }
            ]
        )
        self.assertEqual(breakdown["decision_granularity"], "coarse_intent")
        self.assertEqual(breakdown["incorrect_confident_matches"], 1)
        self.assertEqual(breakdown["correct_ambiguous"], 0)


if __name__ == "__main__":
    unittest.main()
