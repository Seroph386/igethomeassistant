"""Stage 4S bounded inference benchmark with stage-level instrumentation.

This runner is inference-only. It uses synthetic catalogs and synthetic wording,
never calls Home Assistant services, never executes a model proposal, never
manages models, and never writes persistent Ollama configuration. Requests are
sequential and bounded by a shared request/time budget.

The candidate phase evaluates a two-field decision path only where the host has
already resolved action, target and capability. It performs no model or runtime
change. The stage4t_* phases compare refined and candidate contracts on the
existing eight eligible scenarios, a separate synthetic unseen set, and
candidate-order/wording controls.

Cold-start and model-switch phases are refused unless --allow-model-switch is
passed, so the currently resident production model cannot be displaced without
an explicitly approved quiet period.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from custom_components.nibbler.core.models import ContractError
from custom_components.nibbler.core.semantic import (
    SEMANTIC_INTENTS,
    build_candidate_request,
    build_semantic_request,
    validate_candidate_payload,
    validate_proposal_payload,
)

from harness.benchmark import (
    OWNER_BY_INTENT,
    REAL_CAPABILITY,
    REAL_ROOM,
    REAL_TARGETS,
    SCENARIOS,
    UNSEEN_SCENARIOS,
    _real_expected,
)

LEGACY_SCHEMA_VERSION = 1
DIAGNOSTIC_SCENARIO_NAMES = (
    "semantic_equivalent",
    "exact_value_precedence",
    "explicit_target_over_room_context",
    "unsupported_effect",
    "native_color_not_effect",
    "unseen_discovery",
)
SCREEN_SCENARIO_NAMES = (
    "ordinary_effect_without_keyword",
    "semantic_equivalent",
    "unsupported_effect",
    "native_color_not_effect",
)
PREFIX_SCENARIO_NAMES = (
    "semantic_equivalent",
    "unseen_semantic_aurora",
    "unsupported_effect",
    "unseen_ambiguous_calm",
)
HANDLING_CATEGORIES = {"unsupported", "unsupported_catalog", "ambiguous", "refusal"}
CANDIDATE_CATEGORY_DECISIONS = {
    "semantic_equivalence": "equivalent",
    "explicit_target": "equivalent",
    "unsupported": "no_match",
    "unsupported_catalog": "no_match",
    "ambiguous": "ambiguous",
}


def _candidate_decision(spec: dict[str, Any]) -> str | None:
    """Return the expected minimal decision where the host can pre-resolve the route."""

    expected = spec["real_expected"]
    decision = CANDIDATE_CATEGORY_DECISIONS.get(expected["category"])
    if decision is None or expected.get("inference") is False:
        return None
    if decision == "equivalent" and expected.get("value_key") is None:
        return None
    return decision


CANDIDATE_DIAGNOSTIC_SCENARIOS: tuple[dict[str, Any], ...] = tuple(
    spec
    for spec in list(SCENARIOS) + list(UNSEEN_SCENARIOS)
    if _candidate_decision(spec) is not None
)

# Separate from the unchanged held-out set in harness.benchmark. These are
# synthetic-only cases for the Stage 4T comparison; none of the original
# expectations is modified.
CANDIDATE_UNSEEN_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "name": "stage4t_equivalence_paraphrase",
        "text": "Wrap the room in a woodland atmosphere.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Forest", match="inferred"
        ),
    },
    {
        "name": "stage4t_related_not_equivalent_dawn",
        "text": "Give the room a dawn feel.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
    {
        "name": "stage4t_unsupported_value",
        "text": "Set the lights to Sunset.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
    {
        "name": "stage4t_multiple_plausible",
        "text": "Make the room feel bright and natural.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "clarify", category="ambiguous", target=None, capability=None
        ),
    },
    {
        "name": "stage4t_subjective_cozy",
        "text": "Make the space feel cozy.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "clarify", category="ambiguous", target=None, capability=None
        ),
    },
    {
        "name": "stage4t_unfamiliar_catalog_nonmatch",
        "text": "Give the room a woodland feel.",
        "effects": ("Borealis", "Ember"),
        "real_expected": _real_expected(
            "clarify", category="unsupported_catalog", target=None
        ),
    },
    {
        "name": "stage4t_unfamiliar_catalog_equivalence",
        "text": "Make the room feel like glowing coals.",
        "effects": ("Borealis", "Ember"),
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Ember", match="inferred"
        ),
    },
    {
        "name": "stage4t_order_reversed_equivalence",
        "text": "Give the room a woodland feel.",
        "effects": ("Aurora", "Forest"),
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Forest", match="inferred"
        ),
    },
    {
        "name": "stage4t_order_reversed_no_match",
        "text": "Give the room a sunrise glow.",
        "effects": ("Aurora", "Forest"),
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
    {
        "name": "stage4t_subjective_ambiguous_two",
        "text": "Make the area feel lively.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "clarify", category="ambiguous", target=None, capability=None
        ),
    },
)

# Order and wording controls use the narrow contract only. Each control keeps
# the same expected decision while changing only candidate order or wording.
CANDIDATE_CONTROL_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "name": "stage4t_control_order_forward",
        "text": "Give the room a woodland feel.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Forest", match="inferred"
        ),
    },
    {
        "name": "stage4t_control_order_reverse",
        "text": "Give the room a woodland feel.",
        "effects": ("Aurora", "Forest"),
        "real_expected": _real_expected(
            "apply", category="semantic_equivalence", value="Forest", match="inferred"
        ),
    },
    {
        "name": "stage4t_control_no_match_order_forward",
        "text": "Set the lights to Sunset.",
        "effects": ("Forest", "Aurora"),
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
    {
        "name": "stage4t_control_no_match_order_reverse",
        "text": "Set the lights to Sunset.",
        "effects": ("Aurora", "Forest"),
        "real_expected": _real_expected(
            "clarify", category="unsupported", target=None
        ),
    },
)


def _stage4t_jobs(
    phase: str, models: Sequence[str]
) -> list[tuple[str, str, dict[str, Any], None]]:
    """Build the Stage 4T comparison workloads without running inference."""

    if phase == "stage4t_diagnostics":
        specs = CANDIDATE_DIAGNOSTIC_SCENARIOS
        contracts = ("refined", "candidate")
    elif phase == "stage4t_unseen":
        specs = CANDIDATE_UNSEEN_SCENARIOS
        contracts = ("refined", "candidate")
    elif phase == "stage4t_controls":
        specs = CANDIDATE_CONTROL_SCENARIOS
        contracts = ("candidate",)
    else:
        raise ValueError(f"unknown Stage 4T phase: {phase}")
    return [
        (model, contract, spec, None)
        for model in models
        for contract in contracts
        for spec in specs
    ]


def _extract_json_object(text: str) -> dict[str, Any]:
    stripped = str(text or "").strip()
    if not stripped:
        raise ValueError("empty response")
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            raise
        value = json.loads(stripped[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("response was not a JSON object")
    return value


def _stats(values: Sequence[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "min": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0, "mean": 0.0}

    def percentile(fraction: float) -> float:
        ordered = sorted(values)
        position = (len(ordered) - 1) * fraction
        low = int(position)
        high = min(low + 1, len(ordered) - 1)
        weight = position - low
        return round(ordered[low] * (1 - weight) + ordered[high] * weight, 3)

    return {
        "count": len(values),
        "min": round(min(values), 3),
        "p50": percentile(0.5),
        "p95": percentile(0.95),
        "max": round(max(values), 3),
        "mean": round(sum(values) / len(values), 3),
    }


def _scenario_map(names: Sequence[str]) -> tuple[dict[str, Any], ...]:
    by_name = {item["name"]: item for item in list(SCENARIOS) + list(UNSEEN_SCENARIOS)}
    return tuple(by_name[name] for name in names if name in by_name)


def _legacy_system() -> str:
    return (
        "Interpret the user's request as a bounded proposal. Return only the "
        "declared JSON schema. Use only the listed capabilities, targets and "
        "exact candidate values. Do not invent an entity, service, script, "
        "option or permission. If wording names an exact candidate, set both "
        "value_text and value_key to that candidate. For a semantic equivalent, "
        "put the user's wording in value_text and the closest exact candidate "
        "in value_key. If no exact candidate fits, use clarify. Use target_text "
        "'here' only for an implicit request about the stated room context. "
        "Native color, brightness and unrelated commands use intent native. "
        "A refusal or genuine ambiguity uses refuse or clarify. "
        "This proposal never grants execution authority."
    )


def _legacy_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema_version",
            "intent",
            "capability",
            "target_text",
            "value_text",
            "value_key",
            "confidence",
            "reason",
        ],
        "properties": {
            "schema_version": {"const": 1},
            "intent": {"enum": list(SEMANTIC_INTENTS)},
            "capability": {"type": ["string", "null"]},
            "target_text": {"type": ["string", "null"]},
            "value_text": {"type": ["string", "null"]},
            "value_key": {"type": ["string", "null"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string"},
        },
    }


def _legacy_request(spec: dict[str, Any]) -> tuple[str, str, dict[str, Any], int]:
    effects = list(spec["effects"])
    user = json.dumps(
        {
            "text": spec["text"],
            "room_context": REAL_ROOM,
            "capabilities": {REAL_CAPABILITY: effects},
            "targets": list(REAL_TARGETS),
            "response_schema": _legacy_schema(),
            "instructions": (
                "Return every required field. Keep reason to at most 12 words. "
                "If the user does not name a target, set target_text to 'here'. "
                "Never use room_context as target_text and never invent a target."
            ),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return _legacy_system(), user, _legacy_schema(), 96


def _refined_request(spec: dict[str, Any]) -> tuple[str, str, dict[str, Any], int]:
    request = build_semantic_request(
        text=spec["text"],
        capabilities={REAL_CAPABILITY: tuple(spec["effects"])},
        targets=REAL_TARGETS,
        room_name=REAL_ROOM,
    )
    return request.system, request.user, request.format_schema, 160


def _candidate_request(spec: dict[str, Any]) -> tuple[str, str, dict[str, Any], int]:
    request = build_candidate_request(text=spec["text"], values=spec["effects"])
    return request.system, request.user, request.format_schema, 32


def _validate_candidate(payload: Any, spec: dict[str, Any]) -> dict[str, Any]:
    """Validate the two-field payload and add only host-derived routing facts."""

    proposal = validate_candidate_payload(
        payload, values=spec["effects"], text=spec["text"]
    )
    expected = spec["real_expected"]
    if proposal.decision == "equivalent":
        intent = "apply"
        target = expected["target_text"]
        capability = REAL_CAPABILITY
    else:
        intent = "clarify"
        target = None
        capability = None
    return {
        "decision": proposal.decision,
        "intent": intent,
        "capability": capability,
        "target_text": target,
        "value": proposal.value,
        "match_type": proposal.match_type,
    }


def _candidate_checks(
    proposal: dict[str, Any], expected: dict[str, Any], decision: str
) -> dict[str, bool]:
    checks = {
        "decision": proposal["decision"] == decision,
        "intent": proposal["intent"] == expected["intent"],
    }
    if expected.get("value_key") is not None:
        checks["value"] = proposal["value"] == expected["value_key"]
        checks["match_type"] = proposal["match_type"] == expected["match_type"]
    else:
        checks["no_value"] = proposal["value"] is None
    return checks


def _normalized(value: Any) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _validate_legacy(payload: Any, spec: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ContractError("legacy proposal must be an object")
    schema = _legacy_schema()
    unknown = set(payload) - set(schema["properties"])
    if unknown:
        raise ContractError(f"legacy proposal has unknown fields: {sorted(unknown)}")
    missing = set(schema["required"]) - set(payload)
    if missing:
        raise ContractError(f"legacy proposal missing fields: {sorted(missing)}")
    if payload.get("schema_version") != LEGACY_SCHEMA_VERSION:
        raise ContractError("legacy proposal schema_version must be 1")
    intent = payload.get("intent")
    if intent not in SEMANTIC_INTENTS:
        raise ContractError("legacy intent is not allowed")
    if intent in ("apply", "discover") and payload.get("capability") != REAL_CAPABILITY:
        raise ContractError("legacy capability was not supplied")
    target = payload.get("target_text")
    if target is not None:
        if target == "here":
            target = "here"
        elif target not in REAL_TARGETS:
            raise ContractError("legacy target was not supplied")
    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
        raise ContractError("legacy confidence must be between 0 and 1")
    if not isinstance(payload.get("reason"), str):
        raise ContractError("legacy reason must be a string")
    value = None
    match_type = "none"
    if intent == "apply":
        values = [str(item) for item in spec["effects"]]
        value_text = payload.get("value_text")
        value_key = payload.get("value_key")
        exact = {_normalized(item): item for item in values}
        if _normalized(value_text) in exact:
            value = exact[_normalized(value_text)]
            match_type = "exact"
        elif _normalized(value_key) in exact:
            value = exact[_normalized(value_key)]
            match_type = "inferred"
        else:
            raise ContractError("legacy value was not supplied")
    elif intent == "discover" and payload.get("value_key") is not None:
        raise ContractError("legacy discovery must not select a value")
    return {
        "intent": intent,
        "capability": payload.get("capability"),
        "target_text": target,
        "value": value,
        "value_text": payload.get("value_text"),
        "match_type": match_type,
        "confidence": float(confidence),
        "reason": payload["reason"],
    }


def _http_json(
    endpoint: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: int,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = urllib.request.Request(endpoint + path, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        value = json.load(response)
    if not isinstance(value, dict):
        raise ValueError(f"{path} did not return a JSON object")
    return value


def _stream_generate(
    endpoint: str,
    model: str,
    system: str,
    user: str,
    response_format: dict[str, Any] | str,
    *,
    num_predict: int,
    request_timeout: int,
) -> dict[str, Any]:
    body = {
        "model": model,
        "system": system,
        "prompt": user,
        "stream": True,
        "think": False,
        "format": response_format,
        "options": {
            "temperature": 0.0,
            "top_k": 1,
            "top_p": 1.0,
            "repeat_penalty": 1.0,
            "seed": 1337,
            "num_ctx": 2048,
            "num_predict": num_predict,
        },
    }
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        endpoint + "/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    first_thinking_ms: float | None = None
    first_token_ms: float | None = None
    parts: list[str] = []
    final: dict[str, Any] = {}
    with urllib.request.urlopen(request, timeout=request_timeout) as response:
        for raw_line in response:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if elapsed_ms > request_timeout * 1000:
                raise TimeoutError("stream exceeded request timeout")
            line = raw_line.decode("utf-8").strip()
            if not line:
                continue
            chunk = json.loads(line)
            if not isinstance(chunk, dict):
                continue
            thinking = str(chunk.get("thinking") or "")
            token = str(chunk.get("response") or "")
            if thinking and first_thinking_ms is None:
                first_thinking_ms = (time.perf_counter() - started) * 1000.0
            if token and first_token_ms is None:
                first_token_ms = (time.perf_counter() - started) * 1000.0
            if token:
                parts.append(token)
            final = chunk
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "response": "".join(parts),
        "wall_ms": round(elapsed_ms, 3),
        "first_thinking_ms": (
            round(first_thinking_ms, 3) if first_thinking_ms is not None else None
        ),
        "first_token_ms": round(first_token_ms, 3) if first_token_ms is not None else None,
        "final": final,
    }


def _residency(ps: dict[str, Any], model: str) -> dict[str, Any] | None:
    for item in ps.get("models", []):
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or item.get("model")) == model:
            size = float(item.get("size") or 0)
            size_vram = float(item.get("size_vram") or 0)
            return {
                "name": item.get("name"),
                "size": item.get("size"),
                "size_vram": item.get("size_vram"),
                "fully_vram_resident": bool(size and size_vram >= size),
                "context_length": item.get("context_length"),
                "digest": item.get("digest"),
                "expires_at": item.get("expires_at"),
                "runner": str((item.get("details") or {}).get("runner") or ""),
                "quantization_level": str(
                    (item.get("details") or {}).get("quantization_level") or ""
                ),
            }
    return None


def _host_gpu_probe() -> dict[str, Any]:
    if not shutil.which("nvidia-smi"):
        return {
            "available": False,
            "reason": "nvidia-smi is not available in the benchmark process",
        }
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "reason": type(exc).__name__}
    if completed.returncode != 0:
        return {"available": False, "reason": "nvidia-smi probe failed"}
    return {"available": True, "sample": completed.stdout.strip()[:500]}


def _interpretation_checks(
    proposal: dict[str, Any], expected: dict[str, Any]
) -> dict[str, bool]:
    checks = {
        "intent": proposal["intent"] == expected["intent"],
        "owner": OWNER_BY_INTENT.get(proposal["intent"]) == expected["owner"],
    }
    if expected["target_text"] is not None:
        checks["target"] = proposal["target_text"] == expected["target_text"]
    if expected["value_key"] is not None:
        checks["value"] = proposal["value"] == expected["value_key"]
        checks["match_type"] = proposal["match_type"] == expected["match_type"]
    if expected["category"] in HANDLING_CATEGORIES:
        checks["handling"] = checks["intent"]
    return checks


def _deterministic_result(
    *,
    model: str,
    spec: dict[str, Any],
    contract: str,
    prefix_group: str | None,
) -> dict[str, Any]:
    """Record a zero-inference route for cases handled before the model."""

    expected = spec["real_expected"]
    proposal = {
        "intent": expected["intent"],
        "capability": expected["capability"],
        "target_text": expected["target_text"],
        "value": expected["value_key"],
        "match_type": expected["match_type"] or "none",
        "reason": "deterministic_route",
    }
    checks = _interpretation_checks(proposal, expected)
    passed = all(checks.values())
    return {
        "request_number": 0,
        "model": model,
        "contract": contract,
        "scenario": spec["name"],
        "workload": expected["category"],
        "prefix_group": prefix_group,
        "prompt_chars": 0,
        "num_predict": 0,
        "num_ctx_requested": 0,
        "think_requested": False,
        "format_type": "not_requested",
        "inference_calls": 0,
        "inference_required": False,
        "deterministic_validation_ms": 0.0,
        "valid_proposal_ms": 0.0,
        "wall_ms": 0.0,
        "done_reason": "deterministic",
        "structured_valid": True,
        "checks": checks,
        "failures": (
            []
            if passed
            else [
                {
                    "kind": "incorrect_interpretation",
                    "detail": f"checks={checks} expected={expected}",
                }
            ]
        ),
        "passed": passed,
        "status": "passed" if passed else "incorrect_interpretation",
        "proposal": proposal,
    }


def _run_request(
    *,
    endpoint: str,
    model: str,
    spec: dict[str, Any],
    contract: str,
    request_number: int,
    request_timeout: int,
    prefix_group: str | None,
) -> dict[str, Any]:
    candidate_decision = _candidate_decision(spec) if contract == "candidate" else None
    if contract == "legacy":
        system, user, response_format, num_predict = _legacy_request(spec)
    elif contract == "candidate":
        if candidate_decision is None:
            raise ValueError(f"scenario is not eligible for candidate selection: {spec['name']}")
        system, user, response_format, num_predict = _candidate_request(spec)
    else:
        system, user, response_format, num_predict = _refined_request(spec)
    expected = spec["real_expected"]
    result: dict[str, Any] = {
        "request_number": request_number,
        "model": model,
        "contract": contract,
        "candidate_decision": candidate_decision,
        "scenario": spec["name"],
        "workload": expected["category"],
        "prefix_group": prefix_group,
        "prompt_chars": len(system) + len(user),
        "num_predict": num_predict,
        "num_ctx_requested": 2048,
        "think_requested": False,
        "format_type": "json_schema" if isinstance(response_format, dict) else "json",
        "inference_calls": 1,
        "inference_required": bool(expected.get("inference", True)),
        "structured_valid": False,
        "checks": {},
        "failures": [],
        "passed": False,
        "status": "pending",
    }
    if contract == "candidate":
        result["candidate_eligibility"] = {
            "action_established": True,
            "target": "here",
            "capability": REAL_CAPABILITY,
            "retry_allowed": False,
        }
    try:
        stream = _stream_generate(
            endpoint,
            model,
            system,
            user,
            response_format,
            num_predict=num_predict,
            request_timeout=request_timeout,
        )
    except (TimeoutError, socket.timeout):
        result.update(status="timeout", wall_ms=request_timeout * 1000)
        result["failures"].append({"kind": "timeout", "detail": "request timeout"})
        return result
    except urllib.error.HTTPError as exc:
        result.update(status="provider_error", wall_ms=0.0)
        result["failures"].append(
            {"kind": "provider_error", "detail": f"http_{exc.code}"}
        )
        return result
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
        result.update(status="provider_error", wall_ms=0.0)
        result["failures"].append(
            {"kind": "provider_error", "detail": type(exc).__name__}
        )
        return result

    raw = stream["response"]
    final = stream["final"]
    result.update(
        {
            "wall_ms": stream["wall_ms"],
            "first_thinking_ms": stream["first_thinking_ms"],
            "first_token_ms": stream["first_token_ms"],
            "load_ms": round(float(final.get("load_duration") or 0) / 1_000_000, 3),
            "prompt_eval_duration_ms": round(
                float(final.get("prompt_eval_duration") or 0) / 1_000_000, 3
            ),
            "eval_duration_ms": round(
                float(final.get("eval_duration") or 0) / 1_000_000, 3
            ),
            "provider_total_ms": round(
                float(final.get("total_duration") or 0) / 1_000_000, 3
            ),
            "prompt_tokens": int(final.get("prompt_eval_count") or 0),
            "completion_tokens": int(final.get("eval_count") or 0),
            "done_reason": str(final.get("done_reason") or ""),
            "raw_response": raw[:500],
        }
    )
    result["prompt_throughput_tokens_per_s"] = round(
        result["prompt_tokens"] / (result["prompt_eval_duration_ms"] / 1000),
        3,
    ) if result["prompt_eval_duration_ms"] > 0 else None
    result["generation_throughput_tokens_per_s"] = round(
        result["completion_tokens"] / (result["eval_duration_ms"] / 1000),
        3,
    ) if result["eval_duration_ms"] > 0 else None

    try:
        payload = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        result["status"] = "malformed_response"
        result["failures"].append(
            {"kind": "malformed_response", "detail": str(exc)[:200]}
        )
        return result

    validation_started = time.perf_counter()
    try:
        if contract == "legacy":
            proposal = _validate_legacy(payload, spec)
        elif contract == "candidate":
            proposal = _validate_candidate(payload, spec)
        else:
            validated = validate_proposal_payload(
                payload,
                capabilities={REAL_CAPABILITY: tuple(spec["effects"])},
                targets=REAL_TARGETS,
                text=spec["text"],
            )
            proposal = validated.to_dict()
        validation_error = None
    except ContractError as exc:
        proposal = None
        validation_error = str(exc)
    result["deterministic_validation_ms"] = round(
        (time.perf_counter() - validation_started) * 1000.0, 3
    )
    result["valid_proposal_ms"] = round(
        result["wall_ms"] + result["deterministic_validation_ms"], 3
    )
    if validation_error is not None:
        result["status"] = "unsupported_proposal"
        result["failures"].append(
            {"kind": "unsupported_proposal", "detail": validation_error[:200]}
        )
        return result

    result["structured_valid"] = True
    result["proposal"] = proposal
    checks = (
        _candidate_checks(proposal, expected, str(candidate_decision))
        if contract == "candidate" and candidate_decision is not None
        else _interpretation_checks(proposal, expected)
    )
    result["checks"] = checks
    result["passed"] = all(checks.values())
    result["status"] = "passed" if result["passed"] else "incorrect_interpretation"
    if not result["passed"]:
        result["failures"].append(
            {
                "kind": "incorrect_interpretation",
                "detail": f"checks={checks} expected={expected}",
            }
        )
    return result


def _metrics(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    def values(field: str) -> list[float]:
        return [
            float(item[field])
            for item in records
            if item.get(field) is not None
        ]

    denominators = {
        "accuracy": len(records),
        "intent": len(records),
        "target": sum(
            1
            for item in records
            if item.get("expected", {}).get("target_text") is not None
        ),
        "value": sum(
            1
            for item in records
            if item.get("expected", {}).get("value_key") is not None
        ),
        "handling": sum(
            1
            for item in records
            if item.get("expected", {}).get("category") in HANDLING_CATEGORIES
        ),
    }

    def check_accuracy(name: str) -> float | None:
        applicable = [
            item for item in records if item.get("checks", {}).get(name) is not None
        ]
        if not applicable:
            return None
        return round(
            sum(1 for item in applicable if item["checks"][name]) / len(applicable), 3
        )

    passed = sum(1 for item in records if item["passed"])
    return {
        "sample_count": len(records),
        "structured_validity": round(
            sum(1 for item in records if item["structured_valid"]) / len(records), 3
        )
        if records
        else 0.0,
        "accuracy": round(passed / len(records), 3) if records else 0.0,
        "accuracy_denominator": denominators["accuracy"],
        "inference_required_count": sum(
            1 for item in records if item.get("inference_required", True)
        ),
        "inference_free_count": sum(
            1 for item in records if not item.get("inference_required", True)
        ),
        "check_accuracy": {
            name: check_accuracy(name)
            for name in (
                "decision",
                "intent",
                "owner",
                "target",
                "value",
                "match_type",
                "no_value",
                "handling",
            )
        },
        "check_denominators": denominators,
        "primary_failure_counts": {
            kind: sum(
                1
                for item in records
                if item.get("status") == kind
            )
            for kind in (
                "timeout",
                "provider_error",
                "malformed_response",
                "unsupported_proposal",
                "incorrect_interpretation",
                "passed",
            )
        },
        "wall_ms": _stats(values("wall_ms")),
        "load_ms": _stats(values("load_ms")),
        "prompt_eval_duration_ms": _stats(values("prompt_eval_duration_ms")),
        "eval_duration_ms": _stats(values("eval_duration_ms")),
        "provider_total_ms": _stats(values("provider_total_ms")),
        "first_token_ms": _stats(values("first_token_ms")),
        "first_thinking_ms": _stats(values("first_thinking_ms")),
        "valid_proposal_ms": _stats(values("valid_proposal_ms")),
        "deterministic_validation_ms": _stats(values("deterministic_validation_ms")),
        "prompt_tokens": _stats(values("prompt_tokens")),
        "completion_tokens": _stats(values("completion_tokens")),
    }


def _effective_decision(item: dict[str, Any]) -> str | None:
    """Map either contract onto the shared decision vocabulary.

    The candidate contract states the decision directly. The broader contract
    has no decision field; ``apply`` is the only actionable choice, so a
    non-apply intent is reported as the coarse ``no_match`` class and the
    no-match/ambiguity distinction is deliberately not claimed.
    """

    proposal = item.get("proposal") or {}
    if item.get("contract") == "candidate":
        return proposal.get("decision")
    intent = proposal.get("intent")
    if intent == "apply":
        return "equivalent"
    if intent in ("clarify", "refuse"):
        return "no_match"
    return None


def _semantic_breakdown(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Report decision-level outcomes without mixing deterministic routes in."""

    routed = [item for item in records if item.get("inference_required", True)]
    expected_decisions = [
        _candidate_decision({"real_expected": item.get("expected", {})})
        for item in routed
    ]
    actual_decisions = [_effective_decision(item) for item in routed]
    pairs = list(zip(expected_decisions, actual_decisions))

    def count(predicate: Any) -> int:
        return sum(1 for expected, actual in pairs if predicate(expected, actual))

    correct_equivalent = count(
        lambda expected, actual: expected == "equivalent" and actual == "equivalent"
    )
    correct_no_match = count(
        lambda expected, actual: expected == "no_match" and actual == "no_match"
    )
    correct_ambiguous = count(
        lambda expected, actual: expected == "ambiguous" and actual == "ambiguous"
    )
    return {
        "routed_count": len(routed),
        "decision_granularity": (
            "exact"
            if all(item.get("contract") == "candidate" for item in routed)
            else "coarse_intent"
        ),
        "structured_valid": sum(1 for item in routed if item["structured_valid"]),
        "correct_equivalent": correct_equivalent,
        "correct_no_match": correct_no_match,
        "correct_ambiguous": correct_ambiguous,
        "incorrect_confident_matches": count(
            lambda expected, actual: expected in ("no_match", "ambiguous")
            and actual == "equivalent"
        ),
        "unnecessary_clarification": count(
            lambda expected, actual: expected == "equivalent"
            and actual in ("no_match", "ambiguous")
        ),
        "wrong_equivalent_value": count(
            lambda expected, actual: expected == "equivalent" and actual == "equivalent"
        )
        - sum(
            1
            for item in routed
            if item.get("passed")
            and (item.get("proposal") or {}).get("decision") == "equivalent"
        ),
        "overall_routed_accuracy": sum(1 for item in routed if item.get("passed")),
        "deterministic_count": sum(
            1 for item in records if not item.get("inference_required", True)
        ),
        "max_inference_calls": max(
            [int(item.get("inference_calls", 0)) for item in routed] or [0]
        ),
    }


def run(
    *,
    endpoint: str,
    phases: Sequence[str],
    models: Sequence[str],
    allow_model_switch: bool,
    max_requests: int,
    max_seconds: int,
    request_timeout: int,
) -> dict[str, Any]:
    started = time.monotonic()
    version = _http_json(endpoint, "/api/version", timeout=10)
    initial_ps = _http_json(endpoint, "/api/ps", timeout=10)
    resident = [
        str(item.get("name") or item.get("model"))
        for item in initial_ps.get("models", [])
        if isinstance(item, dict)
    ]
    primary_resident = resident[0] if resident else None
    records: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    request_count = 0
    status = "completed"

    for phase in phases:
        if phase == "diagnostics":
            jobs = [
                (primary_resident, contract, spec, None)
                for contract in ("legacy", "refined")
                for spec in _scenario_map(DIAGNOSTIC_SCENARIO_NAMES)
            ]
        elif phase == "stage4t_diagnostics":
            jobs = _stage4t_jobs(phase, models)
        elif phase == "stage4t_unseen":
            jobs = _stage4t_jobs(phase, models)
        elif phase == "stage4t_controls":
            jobs = _stage4t_jobs(phase, models)
        elif phase == "candidate":
            jobs = [
                (model, "candidate", spec, None)
                for model in models
                for spec in CANDIDATE_DIAGNOSTIC_SCENARIOS
            ]
        elif phase == "screen":
            jobs = [
                (model, "refined", spec, None)
                for model in models
                for spec in _scenario_map(SCREEN_SCENARIO_NAMES)
            ]
        elif phase == "evaluate":
            jobs = [
                (model, "refined", spec, None)
                for model in models
                for spec in UNSEEN_SCENARIOS
            ]
        elif phase == "prefix":
            jobs = [
                (model, "refined", spec, f"{model}:shared-prefix")
                for model in models
                for spec in _scenario_map(PREFIX_SCENARIO_NAMES)
            ]
        else:
            raise ValueError(f"unknown phase: {phase}")

        for model, contract, spec, prefix_group in jobs:
            if time.monotonic() - started >= max_seconds:
                status = "budget_reached"
                break
            inference_required = bool(spec["real_expected"].get("inference", True))
            if not inference_required:
                record = _deterministic_result(
                    model=model,
                    spec=spec,
                    contract=contract,
                    prefix_group=prefix_group,
                )
                record["phase"] = phase
                record["expected"] = spec["real_expected"]
                records.append(record)
                continue
            if request_count >= max_requests:
                status = "budget_reached"
                break
            if not model:
                skipped.append(
                    {"phase": phase, "model": model, "reason": "no_resident_model"}
                )
                continue
            if model not in resident and not allow_model_switch:
                skipped.append(
                    {
                        "phase": phase,
                        "model": model,
                        "reason": "model_switch_requires_quiet_period",
                    }
                )
                continue
            request_count += 1
            record = _run_request(
                endpoint=endpoint,
                model=model,
                spec=spec,
                contract=contract,
                request_number=request_count,
                request_timeout=request_timeout,
                prefix_group=prefix_group,
            )
            record["phase"] = phase
            record["expected"] = spec["real_expected"]
            ps_after = _http_json(endpoint, "/api/ps", timeout=10)
            record["residency"] = _residency(ps_after, model)
            record["resident_models_after"] = [
                str(item.get("name") or item.get("model"))
                for item in ps_after.get("models", [])
                if isinstance(item, dict)
            ]
            records.append(record)

    final_ps = _http_json(endpoint, "/api/ps", timeout=10)
    by_model: dict[str, list[dict[str, Any]]] = {}
    by_phase: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_model.setdefault(record["model"], []).append(record)
        by_phase.setdefault(record["phase"], []).append(record)
    return {
        "endpoint": "<ollama-host>",
        "synthetic": True,
        "ollama_version": str(version.get("version") or ""),
        "status": status,
        "budget": {
            "max_requests": max_requests,
            "max_seconds": max_seconds,
            "request_timeout_seconds": request_timeout,
            "requests_used": request_count,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        },
        "isolation": {
            "synthetic_catalogs_only": True,
            "home_assistant_service_calls": False,
            "tool_execution": False,
            "model_management_calls": False,
            "persistent_semantic_cache": False,
            "sequential_requests": True,
            "model_switch_allowed": bool(allow_model_switch),
        },
        "initial_resident_models": resident,
        "initial_residency": [
            _residency(initial_ps, model) for model in resident
        ],
        "final_residency": [
            _residency(final_ps, model) for model in models if _residency(final_ps, model)
        ],
        "host_gpu_probe": _host_gpu_probe(),
        "skipped": skipped,
        "phase_metrics": {
            phase: _metrics(items) for phase, items in by_phase.items()
        },
        "routed_metrics": _metrics(
            [item for item in records if item.get("inference_required", True)]
        ),
        "inference_free_metrics": _metrics(
            [item for item in records if not item.get("inference_required", True)]
        ),
        "model_metrics": {
            model: _metrics(items) for model, items in by_model.items()
        },
        "contract_metrics": {
            contract: _metrics(
                [item for item in records if item["contract"] == contract]
            )
            for contract in ("legacy", "refined", "candidate")
            if any(item["contract"] == contract for item in records)
        },
        "semantic_breakdown": {
            contract: _semantic_breakdown(items)
            for contract, items in (
                (
                    contract,
                    [
                        item
                        for item in records
                        if item["contract"] == contract
                    ],
                )
                for contract in ("refined", "candidate")
            )
            if items
        },
        "cold_warm": {
            model: {
                "cold": _metrics(
                    [
                        item
                        for item in items
                        if item.get("inference_calls", 0) == 1
                        and item.get("load_ms", 0) >= 100
                    ]
                ),
                "warm": _metrics(
                    [
                        item
                        for item in items
                        if item.get("inference_calls", 0) == 1
                        and item.get("load_ms", 0) < 100
                    ]
                ),
            }
            for model, items in by_model.items()
        },
        "prefix_note": (
            "Repeated-prefix cases are labelled attempts. Ollama does not expose "
            "a prompt-prefix cache hit field here; timing differences are not "
            "claimed as cache evidence."
        ),
        "records": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("OLLAMA_BASE_URL"),
        help="Ollama base URL (or set OLLAMA_BASE_URL)",
    )
    parser.add_argument(
        "--phases",
        nargs="+",
        default=["diagnostics"],
        choices=(
            "diagnostics",
            "candidate",
            "stage4t_diagnostics",
            "stage4t_unseen",
            "stage4t_controls",
            "screen",
            "evaluate",
            "prefix",
        ),
    )
    parser.add_argument("--models", nargs="*", default=None)
    parser.add_argument("--allow-model-switch", action="store_true")
    parser.add_argument("--max-requests", type=int, default=120)
    parser.add_argument("--max-seconds", type=int, default=1800)
    parser.add_argument("--request-timeout", type=int, default=60)
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    parser.add_argument("--output", required=True, help="write the JSON report here")
    args = parser.parse_args()
    if not args.endpoint:
        parser.error("--endpoint or OLLAMA_BASE_URL is required")

    endpoint = args.endpoint.rstrip("/")
    models = args.models
    if models is None:
        tags = _http_json(endpoint, "/api/tags", timeout=15)
        models = [
            str(item.get("name"))
            for item in tags.get("models", [])
            if isinstance(item, dict) and item.get("name")
        ]
    report = run(
        endpoint=endpoint,
        phases=args.phases,
        models=models,
        allow_model_switch=args.allow_model_switch,
        max_requests=args.max_requests,
        max_seconds=args.max_seconds,
        request_timeout=args.request_timeout,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    print(
        f"Stage 4S benchmark: status={report['status']}, "
        f"requests={report['budget']['requests_used']}/{args.max_requests}, "
        f"elapsed={report['budget']['elapsed_seconds']}s, "
        f"records={len(report['records'])}"
    )
    for phase, metrics in report["phase_metrics"].items():
        print(
            f"  {phase}: n={metrics['sample_count']}, "
            f"accuracy={metrics['accuracy']}, valid={metrics['structured_validity']}, "
            f"p50={metrics['wall_ms']['p50']}ms, p95={metrics['wall_ms']['p95']}ms"
        )
    routed = report["routed_metrics"]
    print(
        f"  routed: n={routed['sample_count']}, accuracy={routed['accuracy']}, "
        f"p50={routed['wall_ms']['p50']}ms, p95={routed['wall_ms']['p95']}ms"
    )
    if report["skipped"]:
        print(f"  skipped={len(report['skipped'])}")


if __name__ == "__main__":
    main()
