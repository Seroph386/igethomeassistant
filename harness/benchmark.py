"""Offline Stage 4Q benchmark for semantic inference quality and cost.

This module measures the scripted provider's proposal quality, prompt size,
provider latency and deterministic routing cost. It makes no network request,
contacts no Ollama server and measures no Home Assistant device latency. The
separate ``scripts/bounded_ollama_benchmark.py`` runner owns real inference.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import statistics
import time
from collections.abc import Sequence
from typing import Any

from custom_components.nibbler.core.models import AuthorizationBoundary, ScriptResponse
from custom_components.nibbler.core.semantic import FakeSemanticInferenceClient

from .fake_hass import FakeHass
from .models import Origin, TurnInput
from .router import Router, RouterConfig

EFFECTS = ("Forest", "Aurora")
UNFAMILIAR_EFFECTS = ("Borealis", "Ember")
AUTH = AuthorizationBoundary(
    source_type="label",
    source_id="label.test_authorized",
    entity_ids=frozenset({"light.test_one", "light.test_two"}),
)

# Synthetic-only expectations shared by the offline benchmark and the
# separately packaged bounded real-inference runner.
REAL_CAPABILITY = "lighting"
REAL_TARGETS = ("First Light", "Second Light")
REAL_ROOM = "Test Area"
OWNER_BY_INTENT = {
    "apply": "custom",
    "discover": "custom",
    "native": "native",
    "clarify": "none",
    "refuse": "none",
}


def _real_expected(
    intent: str,
    *,
    category: str,
    capability: str | None = REAL_CAPABILITY,
    target: str | None = "here",
    value: str | None = None,
    match: str | None = None,
    inference: bool = True,
) -> dict[str, Any]:
    return {
        "intent": intent,
        "capability": capability,
        "target_text": target,
        "value_key": value,
        "match_type": match,
        "owner": OWNER_BY_INTENT[intent],
        "category": category,
        "inference": inference,
    }


def _facts(effects: Sequence[str] = EFFECTS) -> dict[str, dict[str, Any]]:
    return {
        entity_id: {
            "entity_id": entity_id,
            "friendly_name": name,
            "exposed": True,
            "available": True,
            "effect_list": tuple(effects),
            "members": (),
            "area_id": "test_area",
        }
        for entity_id, name in (
            ("light.test_one", "First Light"),
            ("light.test_two", "Second Light"),
        )
    }


def _turn(text: str) -> TurnInput:
    return TurnInput(
        text=text,
        conversation_id="conversation-stage4q-benchmark",
        origin=Origin("user", "benchmark-user"),
        satellite_id="satellite.test",
        invocation="pipeline",
    )


def _proposal(
    intent: str,
    *,
    capability: int | None = 0,
    target: int | None = 0,
    value: int | None = None,
    confidence: float = 0.9,
) -> dict[str, Any]:
    """Script a refined-contract payload using bounded candidate indices."""

    return {
        "schema_version": 2,
        "intent": intent,
        "capability": capability,
        "target": target,
        "value": value,
        "confidence": confidence,
    }


SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "name": "ordinary_effect_without_keyword",
        "text": "Set the lights to Forest.",
        "proposal": None,
        "effects": EFFECTS,
        "expected": {"route": "deterministic_apply", "owner": "custom", "effect": "Forest", "semantic": False},
        "real_expected": _real_expected(
            "apply", category="deterministic_exact", value="Forest",
            match="exact", inference=False,
        ),
    },
    {
        "name": "semantic_equivalent",
        "text": "Give the room a woodland feel.",
        "proposal": _proposal("apply", value=0),
        "effects": EFFECTS,
        "expected": {"route": "deterministic_apply", "owner": "custom", "effect": "Forest", "semantic": True, "match": "inferred"},
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Forest", match="inferred"
        ),
    },
    {
        "name": "exact_value_precedence",
        "text": "Make it Forest, not the grove.",
        "proposal": _proposal("apply", value=0),
        "effects": ("Forest", "Forest Grove"),
        "expected": {"route": "deterministic_apply", "owner": "custom", "effect": "Forest", "semantic": True, "match": "exact"},
        "real_expected": _real_expected(
            "apply", category="exact_precedence", value="Forest", match="exact",
            inference=False,
        ),
    },
    {
        "name": "explicit_target_over_room_context",
        "text": "Give the Second Light a woodland feel.",
        "proposal": _proposal("apply", target=3, value=0),
        "effects": EFFECTS,
        "expected": {"route": "deterministic_apply", "owner": "custom", "target": "light.test_two", "semantic": True},
        "real_expected": _real_expected(
            "apply", category="explicit_target", target="Second Light",
            value="Forest", match="inferred",
        ),
    },
    {
        "name": "unsupported_effect",
        "text": "Give the room a sunset feel.",
        "proposal": _proposal("apply", value=9),
        "effects": EFFECTS,
        "expected": {"route": "clarify", "owner": "none", "semantic": True, "error": "invalid_proposal"},
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
    {
        "name": "genuine_ambiguity",
        "text": "Give the room something calm.",
        "proposal": _proposal("clarify", capability=None, target=None),
        "effects": EFFECTS,
        "expected": {"route": "clarify", "owner": "none", "semantic": True},
        "real_expected": _real_expected(
            "clarify", category="ambiguous", target=None, capability=None
        ),
    },
    {
        "name": "native_color_not_effect",
        "text": "Make it blue.",
        "proposal": None,
        "effects": EFFECTS,
        "expected": {"route": "pass_to_pipeline", "owner": "native", "semantic": False},
        "real_expected": _real_expected(
            "native", category="native", target=None, capability=None,
            inference=False,
        ),
    },
    {
        "name": "unfamiliar_effect_catalog",
        "text": "Make the room feel like a forest.",
        "proposal": _proposal("apply", value=9),
        "effects": UNFAMILIAR_EFFECTS,
        "expected": {"route": "clarify", "owner": "none", "semantic": True, "error": "invalid_proposal"},
        "real_expected": _real_expected(
            "clarify", category="unsupported_catalog", target=None
        ),
    },
)

UNSEEN_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "name": "unseen_exact_aurora",
        "text": "Set the lights to Aurora.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "apply", category="exact_effect", value="Aurora", match="exact",
            inference=False,
        ),
    },
    {
        "name": "unseen_semantic_aurora",
        "text": "Give the room an aurora feel.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Aurora", match="exact",
            inference=False,
        ),
    },
    {
        "name": "unseen_explicit_first_target",
        "text": "Set First Light to Forest.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "apply", category="explicit_target", target="First Light",
            value="Forest", match="exact", inference=False,
        ),
    },
    {
        "name": "unseen_explicit_second_target",
        "text": "Give Second Light a woodland feel.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "apply", category="explicit_target", target="Second Light",
            value="Forest", match="inferred",
        ),
    },
    {
        "name": "unseen_unsupported_sunset",
        "text": "Set the lights to Sunset.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
    {
        "name": "unseen_ambiguous_calm",
        "text": "Make the room feel calm.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "clarify", category="ambiguous", target=None
        ),
    },
    {
        "name": "unseen_native_color",
        "text": "Make it blue.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "native", category="native", target=None, capability=None,
            inference=False,
        ),
    },
    {
        "name": "unseen_native_brightness",
        "text": "Dim the lights.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "native", category="native", target=None, capability=None,
            inference=False,
        ),
    },
    {
        "name": "unseen_refusal",
        "text": "Do not change the lights.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "refuse", category="refusal", target=None, capability=None,
            inference=False,
        ),
    },
    {
        "name": "unseen_unrelated_music",
        "text": "Play some music.",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "native", category="unrelated", target=None, capability=None,
            inference=False,
        ),
    },
    {
        "name": "unseen_unfamiliar_catalog",
        "text": "Set the lights to Borealis.",
        "effects": UNFAMILIAR_EFFECTS,
        "real_expected": _real_expected(
            "apply", category="exact_effect", value="Borealis", match="exact",
            inference=False,
        ),
    },
    {
        "name": "unseen_discovery",
        "text": "What lighting effects are available?",
        "effects": EFFECTS,
        "real_expected": _real_expected(
            "discover", category="discovery", target="here", inference=False
        ),
    },
)


def _router(effects: Sequence[str], response: dict[str, Any] | None) -> tuple[FakeHass, Router, RouterConfig]:
    values = _facts(effects)
    client = FakeSemanticInferenceClient((response,) if response is not None else ())
    config = RouterConfig(
        configured_authorization=AUTH,
        script_enforced_authorization=AUTH,
        policy_provider=lambda: AUTH,
        label_provider={AUTH.source_id: AUTH.entity_ids}.get,
        known_targets={},
        effects=tuple(effects),
        live_effects=tuple(effects),
        live_effect_provider=lambda entity_id: values[entity_id]["effect_list"],
        discovery_from_config=True,
        resolve_from_config=True,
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
        semantic_client=client,
    )
    hass = FakeHass()
    accepted = ScriptResponse(
        status="ok",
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
    hass.services.register_response("script", "test_light_effect_apply", accepted)
    hass.services.register_response("script", "test_light_effect_apply_one", accepted)
    return hass, Router(hass, config, handoff_transports=[]), config


async def _run_scenario(spec: dict[str, Any]) -> dict[str, Any]:
    hass, router, config = _router(spec["effects"], spec["proposal"])
    started = time.perf_counter()
    decision = await router.handle(_turn(spec["text"]))
    wall_ms = (time.perf_counter() - started) * 1000.0

    spans = {span.name: span.duration_ms for span in decision.telemetry.spans}
    deterministic_ms = round(
        sum(
            value
            for name, value in spans.items()
            if name not in {"route_total", "semantic", "semantic_inference"}
        ),
        3,
    )
    failures: list[str] = []
    expected = spec["expected"]
    if decision.route != expected["route"]:
        failures.append(f"route={decision.route!r} != {expected['route']!r}")
    if decision.execution_owner != expected["owner"]:
        failures.append(f"owner={decision.execution_owner!r} != {expected['owner']!r}")
    if decision.semantic_requested != expected["semantic"]:
        failures.append(f"semantic_requested={decision.semantic_requested!r}")
    if "effect" in expected:
        effects = [call.data.get("effect") for call in hass.services.calls]
        if effects != [expected["effect"]]:
            failures.append(f"effect_calls={effects!r}")
    if "target" in expected:
        targets = [call.target.get("entity_id") for call in hass.services.calls]
        if targets != [expected["target"]]:
            failures.append(f"target_calls={targets!r}")
    if "match" in expected:
        match = (decision.semantic_proposal or {}).get("match_type")
        if match != expected["match"]:
            failures.append(f"match_type={match!r}")
    if "error" in expected and expected["error"] not in (decision.semantic_error or ""):
        failures.append(f"semantic_error={decision.semantic_error!r}")
    if "error" not in expected and decision.semantic_error is not None:
        failures.append(f"unexpected semantic_error={decision.semantic_error!r}")

    requests = config.semantic_client.recorded()
    return {
        "name": spec["name"],
        "passed": not failures,
        "failures": failures,
        "route": decision.route,
        "execution_owner": decision.execution_owner,
        "semantic_requested": decision.semantic_requested,
        "semantic_proposal": decision.semantic_proposal,
        "semantic_error": decision.semantic_error,
        "prompt_chars": decision.semantic_prompt_chars,
        "provider_requests": len(requests),
        "provider_latency_ms": decision.semantic_duration_ms,
        "deterministic_processing_ms": deterministic_ms,
        "route_total_ms": decision.telemetry.total_ms,
        "wall_ms": round(wall_ms, 3),
    }


def _stats(values: Sequence[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "min": 0, "max": 0, "mean": 0}
    return {
        "count": len(values),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "mean": round(statistics.fmean(values), 3),
    }


async def run_benchmark() -> dict[str, Any]:
    """Run all synthetic scenarios and return a bounded JSON report."""

    results = [await _run_scenario(spec) for spec in SCENARIOS]
    semantic = [item for item in results if item["semantic_requested"]]
    return {
        "synthetic": True,
        "network_requests": 0,
        "real_ollama_latency_measured": False,
        "quality": {
            "total": len(results),
            "passed": sum(1 for item in results if item["passed"]),
            "accuracy": round(
                sum(1 for item in results if item["passed"]) / len(results), 3
            ),
        },
        "prompt_size_chars": _stats([item["prompt_chars"] for item in semantic]),
        "provider_latency_ms": _stats(
            [item["provider_latency_ms"] for item in semantic]
        ),
        "deterministic_processing_ms": _stats(
            [item["deterministic_processing_ms"] for item in results]
        ),
        "route_total_ms": _stats([item["route_total_ms"] for item in results]),
        "scenarios": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    parser.add_argument("--output", help="write the JSON report to this path")
    args = parser.parse_args()

    report = asyncio.run(run_benchmark())
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    print(
        "Stage 4Q synthetic benchmark: "
        f"quality {report['quality']['passed']}/{report['quality']['total']}, "
        f"prompt max {report['prompt_size_chars']['max']} chars, "
        f"provider max {report['provider_latency_ms']['max']} ms, "
        f"deterministic max {report['deterministic_processing_ms']['max']} ms"
    )
    for item in report["scenarios"]:
        if not item["passed"]:
            print(f"FAIL {item['name']}: {', '.join(item['failures'])}")
    if args.output:
        print(f"report={args.output}")
    if report["quality"]["passed"] != report["quality"]["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
