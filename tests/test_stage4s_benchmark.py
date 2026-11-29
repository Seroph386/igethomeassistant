"""Regressions for the Stage 4S bounded benchmark runner.

The runner is imported from ``scripts`` without contacting a real Ollama host.
These tests cover the model-switch guard and the corrected metric denominators;
real inference remains a separately budgeted, synthetic-catalog activity.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stage4s_benchmark.py"
_SPEC = importlib.util.spec_from_file_location("stage4s_benchmark", _SCRIPT)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError(f"cannot load {_SCRIPT}")
stage4s = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(stage4s)


class Stage4SBenchmarkTests(unittest.TestCase):
    def test_known_scenario_lists_are_complete(self) -> None:
        names = {item["name"] for item in list(stage4s.SCENARIOS) + list(stage4s.UNSEEN_SCENARIOS)}
        for group in (
            stage4s.DIAGNOSTIC_SCENARIO_NAMES,
            stage4s.SCREEN_SCENARIO_NAMES,
            stage4s.PREFIX_SCENARIO_NAMES,
        ):
            with self.subTest(group=group):
                self.assertEqual(len(group), len(set(group)))
                self.assertTrue(set(group).issubset(names))
                self.assertEqual(len(stage4s._scenario_map(group)), len(group))

    def test_non_resident_model_is_skipped_without_quiet_period(self) -> None:
        def fake_http(
            endpoint: str,
            path: str,
            payload: dict[str, object] | None = None,
            *,
            timeout: int,
        ) -> dict[str, object]:
            self.assertEqual(endpoint, "http://ollama.invalid")
            if path == "/api/version":
                return {"version": "mock"}
            if path == "/api/ps":
                return {
                    "models": [
                        {
                            "name": "qwen3:8b",
                            "model": "qwen3:8b",
                            "size": 100,
                            "size_vram": 100,
                            "context_length": 2048,
                            "digest": "digest",
                            "details": {"runner": "mock", "quantization_level": "Q4_K_M"},
                        }
                    ]
                }
            raise AssertionError(f"unexpected request: {path}")

        with patch.object(stage4s, "_http_json", side_effect=fake_http), patch.object(
            stage4s,
            "_host_gpu_probe",
            return_value={"available": False, "reason": "mock"},
        ):
            report = stage4s.run(
                endpoint="http://ollama.invalid",
                phases=("screen",),
                models=("granite4.2:3b",),
                allow_model_switch=False,
                max_requests=10,
                max_seconds=60,
                request_timeout=5,
            )

        self.assertEqual(len(report["skipped"]), 2)
        self.assertEqual(
            {item["scenario"] for item in report["records"]},
            {"ordinary_effect_without_keyword", "native_color_not_effect"},
        )
        self.assertTrue(
            all(item["inference_calls"] == 0 for item in report["records"])
        )
        self.assertEqual(
            {tuple(sorted(item.items())) for item in report["skipped"]},
            {
                tuple(
                    sorted(
                        {
                            "phase": "screen",
                            "model": "granite4.2:3b",
                            "reason": "model_switch_requires_quiet_period",
                        }.items()
                    )
                )
            },
        )
        self.assertFalse(report["isolation"]["model_switch_allowed"])
        self.assertEqual(report["initial_resident_models"], ["qwen3:8b"])

    def test_inference_free_scenarios_never_call_the_model(self) -> None:
        def fake_http(
            endpoint: str,
            path: str,
            payload: dict[str, object] | None = None,
            *,
            timeout: int,
        ) -> dict[str, object]:
            if path == "/api/version":
                return {"version": "mock"}
            if path == "/api/ps":
                return {
                    "models": [
                        {
                            "name": "qwen3:8b",
                            "model": "qwen3:8b",
                            "size_vram": 100,
                            "context_length": 2048,
                        }
                    ]
                }
            raise AssertionError(f"unexpected request: {path}")

        with patch.object(stage4s, "_http_json", side_effect=fake_http), patch.object(
            stage4s,
            "_host_gpu_probe",
            return_value={"available": False, "reason": "mock"},
        ), patch.object(
            stage4s, "_run_request", side_effect=AssertionError("inference was requested")
        ):
            report = stage4s.run(
                endpoint="http://ollama.invalid",
                phases=("evaluate",),
                models=("qwen3:8b",),
                allow_model_switch=False,
                max_requests=0,
                max_seconds=60,
                request_timeout=5,
            )

        self.assertEqual(report["budget"]["requests_used"], 0)
        self.assertGreaterEqual(len(report["records"]), 3)
        self.assertTrue(all(item["inference_calls"] == 0 for item in report["records"]))
        self.assertTrue(all(item["passed"] for item in report["records"]))

    def test_metrics_use_applicable_denominators(self) -> None:
        records = [
            {
                "expected": {
                    "target_text": None,
                    "value_key": None,
                    "category": "native",
                },
                "checks": {"intent": True, "owner": True},
                "passed": True,
                "status": "passed",
                "inference_required": True,
                "structured_valid": True,
                "wall_ms": 10.0,
            },
            {
                "expected": {
                    "target_text": "here",
                    "value_key": None,
                    "category": "discovery",
                },
                "checks": {"intent": True, "owner": True, "target": False},
                "passed": False,
                "status": "incorrect_interpretation",
                "inference_required": False,
                "structured_valid": True,
                "wall_ms": 20.0,
            },
        ]
        metrics = stage4s._metrics(records)
        self.assertEqual(metrics["inference_required_count"], 1)
        self.assertEqual(metrics["inference_free_count"], 1)
        self.assertEqual(metrics["check_denominators"]["target"], 1)
        self.assertEqual(metrics["check_denominators"]["value"], 0)
        self.assertEqual(metrics["check_denominators"]["handling"], 0)
        self.assertEqual(metrics["check_accuracy"]["target"], 0.0)
        self.assertIsNone(metrics["check_accuracy"]["value"])
        self.assertEqual(metrics["primary_failure_counts"]["incorrect_interpretation"], 1)
        self.assertEqual(metrics["primary_failure_counts"]["passed"], 1)
        self.assertEqual(metrics["wall_ms"]["p95"], 19.5)


if __name__ == "__main__":
    unittest.main()
