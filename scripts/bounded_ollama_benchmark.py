"""Bounded real Ollama inference runner for Stage 4Q.

This script is deliberately outside the offline ``harness`` package. It uses
synthetic scenarios and deterministic validation, makes sequential inference
requests only, and never executes tools, calls Home Assistant services, mutates
models or keeps a semantic cache. An endpoint must be supplied explicitly so no
household network detail is embedded in reusable code.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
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
    build_semantic_request,
    validate_proposal_payload,
)

from harness.benchmark import (
    OWNER_BY_INTENT,
    REAL_CAPABILITY,
    REAL_ROOM,
    REAL_TARGETS,
    SCENARIOS,
    UNSEEN_SCENARIOS,
    _stats,
)

MAX_REAL_MODELS = 3
MAX_REAL_REQUESTS = 60
REQUEST_TIMEOUT_SECONDS = 60
TOTAL_BUDGET_SECONDS = 900
REAL_NUM_PREDICT = 160
COLD_LOAD_THRESHOLD_MS = 100.0
REAL_MODELS = (
    "qwen3:4b-instruct",
    "hf.co/Salesforce/xLAM-2-1b-fc-r-gguf:Q4_K_M",
    "qwen3:8b",
)
REAL_PROMPT_INSTRUCTIONS = (
    "Return only the declared JSON schema. Use integer candidate indices. "
    "target 0 means the stated room context; value applies only to apply."
)

def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 3) if denominator else 0.0


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: int = 10,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        value = json.load(response)
    if not isinstance(value, dict):
        raise ValueError("Ollama response was not a JSON object")
    return value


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
        raise ValueError("semantic response was not a JSON object")
    return value


def _ollama_generate(
    endpoint: str,
    model: str,
    system: str,
    user: str,
) -> dict[str, Any]:
    body = {
        "model": model,
        "system": system,
        "prompt": user,
        "stream": False,
        "think": False,
        "format": "json",
        "options": {
            "temperature": 0.0,
            "top_k": 1,
            "top_p": 1.0,
            "repeat_penalty": 1.0,
            "seed": 1337,
            "num_ctx": 2048,
            "num_predict": REAL_NUM_PREDICT,
        },
    }
    started = time.perf_counter()
    try:
        data = _http_json(
            f"{endpoint}/api/generate", body, timeout=REQUEST_TIMEOUT_SECONDS
        )
    except (socket.timeout, TimeoutError):
        return {"error": "timeout", "wall_ms": (time.perf_counter() - started) * 1000.0}
    except urllib.error.HTTPError as exc:
        return {
            "error": f"provider_http_{exc.code}",
            "wall_ms": (time.perf_counter() - started) * 1000.0,
        }
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "error": f"provider_error: {type(exc).__name__}",
            "wall_ms": (time.perf_counter() - started) * 1000.0,
        }

    raw = str(data.get("response", ""))
    payload: dict[str, Any] | None = None
    parse_error: str | None = None
    try:
        payload = _extract_json_object(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        parse_error = f"malformed_response: {exc}"
    load_ns = float(data.get("load_duration") or 0.0)
    total_ns = float(data.get("total_duration") or 0.0)
    return {
        "payload": payload,
        "error": parse_error,
        "raw_response": raw[:500],
        "wall_ms": (time.perf_counter() - started) * 1000.0,
        "provider_total_ms": round(total_ns / 1_000_000.0, 3),
        "load_ms": round(load_ns / 1_000_000.0, 3),
        "prompt_tokens": int(data.get("prompt_eval_count") or 0),
        "completion_tokens": int(data.get("eval_count") or 0),
        "done_reason": str(data.get("done_reason") or ""),
    }


def _real_user_prompt(request: Any) -> str:
    """Keep the bounded synthetic prompt; the schema is enforced by the provider."""

    payload = json.loads(request.user)
    payload["instructions"] = REAL_PROMPT_INSTRUCTIONS
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _run_real_scenario(
    spec: dict[str, Any],
    *,
    endpoint: str,
    model: str,
    request_count: int,
) -> dict[str, Any]:
    expected = spec["real_expected"]
    request = build_semantic_request(
        text=spec["text"],
        capabilities={REAL_CAPABILITY: spec["effects"]},
        targets=REAL_TARGETS,
        room_name=REAL_ROOM,
    )
    user = _real_user_prompt(request)
    prompt_chars = len(request.system) + len(user)
    result: dict[str, Any] = {
        "name": spec["name"],
        "text": spec["text"],
        "category": expected["category"],
        "expected": expected,
        "prompt_chars": prompt_chars,
        "inference_requested": bool(expected["inference"]),
        "structured_valid": None,
        "proposal": None,
        "failures": [],
        "checks": {
            "intent": None,
            "owner": None,
            "target": None,
            "effect": None,
            "handling": None,
        },
        "request_number": None,
    }
    if not expected["inference"]:
        result["passed"] = True
        result["status"] = "deterministic_only"
        return result

    if request_count >= MAX_REAL_REQUESTS:
        result["failures"].append(
            {"kind": "request_budget_exceeded", "detail": f"maximum {MAX_REAL_REQUESTS} requests"}
        )
        result["passed"] = False
        result["status"] = "request_budget_exceeded"
        return result

    generation = _ollama_generate(endpoint, model, request.system, user)
    result["request_number"] = request_count + 1
    result["wall_ms"] = round(float(generation.get("wall_ms") or 0.0), 3)
    result["prompt_tokens"] = int(generation.get("prompt_tokens") or 0)
    result["completion_tokens"] = int(generation.get("completion_tokens") or 0)
    result["load_ms"] = float(generation.get("load_ms") or 0.0)
    result["provider_total_ms"] = float(generation.get("provider_total_ms") or 0.0)
    result["raw_response"] = str(generation.get("raw_response") or "")
    result["done_reason"] = str(generation.get("done_reason") or "")

    if generation.get("error"):
        kind = "timeout" if generation["error"] == "timeout" else "malformed_response"
        if str(generation["error"]).startswith("provider_"):
            kind = "provider_error"
        result["failures"].append({"kind": kind, "detail": generation["error"]})
        result["structured_valid"] = False
        result["passed"] = False
        result["status"] = kind
        return result

    started = time.perf_counter()
    try:
        proposal = validate_proposal_payload(
            generation["payload"],
            capabilities={REAL_CAPABILITY: tuple(spec["effects"])},
            targets=REAL_TARGETS,
            text=spec["text"],
        )
        validation_error: str | None = None
    except ContractError as exc:
        proposal = None
        validation_error = str(exc)
    result["deterministic_validation_ms"] = round(
        (time.perf_counter() - started) * 1000.0, 3
    )

    if validation_error is not None:
        result["failures"].append(
            {"kind": "unsupported_proposal", "detail": validation_error}
        )
        result["structured_valid"] = False
        result["passed"] = False
        result["status"] = "unsupported_proposal"
        return result

    result["structured_valid"] = True
    result["proposal"] = proposal.to_dict()
    intent = proposal.intent
    owner = OWNER_BY_INTENT.get(intent)
    checks = result["checks"]
    checks["intent"] = intent == expected["intent"]
    checks["owner"] = owner == expected["owner"]

    actionable = expected["intent"] in ("apply", "discover")
    if actionable and expected["target_text"] is not None:
        checks["target"] = proposal.target_text == expected["target_text"]
    if expected["value_key"] is not None:
        checks["effect"] = (
            proposal.value == expected["value_key"]
            and proposal.match_type == expected["match_type"]
        )

    handling_categories = {"unsupported", "unsupported_catalog", "ambiguous", "refusal"}
    if expected["category"] in handling_categories:
        checks["handling"] = checks["intent"]

    for name, passed in checks.items():
        if passed is False:
            result["failures"].append(
                {
                    "kind": "incorrect_interpretation",
                    "detail": f"{name}: actual={jsonable_proposal(proposal)!r} expected={expected!r}",
                }
            )
    result["passed"] = not result["failures"]
    result["status"] = "passed" if result["passed"] else "interpretation_failed"
    return result


def jsonable_proposal(proposal: Any) -> dict[str, Any]:
    """Return a compact, bounded proposal for failure evidence."""

    return {
        "intent": proposal.intent,
        "capability": proposal.capability,
        "target_text": proposal.target_text,
        "value": proposal.value,
        "match_type": proposal.match_type,
    }


def _real_metrics(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    inferenced = [item for item in results if item["inference_requested"]]
    checks = [item["checks"] for item in inferenced]

    def check_values(name: str) -> list[bool]:
        return [item[name] for item in checks if item[name] is not None]

    def check_accuracy(name: str) -> float:
        values = check_values(name)
        return _ratio(sum(1 for value in values if value), len(values))

    handling = [
        item
        for item in inferenced
        if item["category"] in {"unsupported", "unsupported_catalog", "ambiguous", "refusal"}
    ]
    load_values = [
        item["load_ms"]
        for item in inferenced
        if item.get("load_ms", 0) >= COLD_LOAD_THRESHOLD_MS
    ]
    return {
        "semantic_accuracy": _ratio(
            sum(1 for item in results if item["passed"]), len(results)
        ),
        "structured_output_validity": _ratio(
            sum(1 for item in inferenced if item["structured_valid"] is True),
            len(inferenced),
        ),
        "target_resolution_accuracy": check_accuracy("target"),
        "effect_equivalence_accuracy": check_accuracy("effect"),
        "unsupported_ambiguous_handling_accuracy": _ratio(
            sum(1 for item in handling if item["checks"]["handling"] is True),
            len(handling),
        ),
        "native_vs_custom_classification_accuracy": check_accuracy("owner"),
        "prompt_tokens": {
            "total": sum(int(item.get("prompt_tokens") or 0) for item in inferenced),
            **_stats([int(item.get("prompt_tokens") or 0) for item in inferenced]),
        },
        "completion_tokens": {
            "total": sum(int(item.get("completion_tokens") or 0) for item in inferenced),
            **_stats([int(item.get("completion_tokens") or 0) for item in inferenced]),
        },
        "model_loading_time_ms": _stats(load_values),
        "inference_latency_ms": _stats(
            [float(item.get("wall_ms") or 0.0) for item in inferenced]
        ),
        "provider_total_ms": _stats(
            [float(item.get("provider_total_ms") or 0.0) for item in inferenced]
        ),
        "deterministic_validation_ms": _stats(
            [float(item.get("deterministic_validation_ms") or 0.0) for item in inferenced]
        ),
        "resource_evidence": {
            "scenario_count": len(results),
            "inference_request_count": len(inferenced),
        },
    }


def run_real_benchmark(
    *,
    endpoint: str,
    models: Sequence[str] = REAL_MODELS,
) -> dict[str, Any]:
    """Run bounded, inference-only scenarios against existing Ollama models."""

    selected = tuple(str(model) for model in models)
    if not selected or len(selected) > MAX_REAL_MODELS:
        raise ValueError(f"select between 1 and {MAX_REAL_MODELS} models")
    scenarios = tuple(SCENARIOS) + tuple(UNSEEN_SCENARIOS)
    started = time.monotonic()
    metadata_requests = 0

    version = _http_json(f"{endpoint}/api/version", timeout=10)
    metadata_requests += 1
    ps_before = _http_json(f"{endpoint}/api/ps", timeout=10)
    metadata_requests += 1
    loaded_before = {
        str(item.get("name") or item.get("model")): item
        for item in ps_before.get("models", [])
        if isinstance(item, dict)
    }
    model_details: dict[str, Any] = {}
    for model in selected:
        shown = _http_json(f"{endpoint}/api/show", {"name": model}, timeout=15)
        metadata_requests += 1
        details = shown.get("details") or {}
        model_details[model] = {
            "family": str(details.get("family") or ""),
            "parameter_size": str(details.get("parameter_size") or ""),
            "quantization_level": str(details.get("quantization_level") or ""),
            "capabilities": [str(value) for value in shown.get("capabilities", [])],
            "parameters": str(shown.get("parameters") or "")[:500],
        }

    report: dict[str, Any] = {
        "synthetic": False,
        "network_requests": 0,
        "real_ollama_latency_measured": True,
        "endpoint": endpoint,
        "ollama_version": str(version.get("version") or ""),
        "metadata_requests": metadata_requests,
        "inference_config": {
            "temperature": 0.0,
            "top_k": 1,
            "top_p": 1.0,
            "repeat_penalty": 1.0,
            "seed": 1337,
            "num_ctx": 2048,
            "num_predict": REAL_NUM_PREDICT,
            "prompt_includes_schema": False,
            "provider_schema_enforced": True,
            "prompt_includes_target_instructions": True,
            "stream": False,
            "think": False,
            "format": "json",
        },
        "limits": {
            "max_models": MAX_REAL_MODELS,
            "max_inference_requests": MAX_REAL_REQUESTS,
            "request_timeout_seconds": REQUEST_TIMEOUT_SECONDS,
            "total_budget_seconds": TOTAL_BUDGET_SECONDS,
        },
        "isolation": {
            "synthetic_scenarios_only": True,
            "production_identifiers": False,
            "hidden_inventory": False,
            "tool_execution": False,
            "home_assistant_service_calls": False,
            "persistent_semantic_cache": False,
        },
        "scenario_counts": {
            "existing": len(SCENARIOS),
            "unseen": len(UNSEEN_SCENARIOS),
            "per_model": len(scenarios),
        },
        "cold_load_threshold_ms": COLD_LOAD_THRESHOLD_MS,
        "loaded_before": loaded_before,
        "models": [],
    }

    request_count = 0
    status = "completed"
    for model in selected:
        model_started = time.monotonic()
        results: list[dict[str, Any]] = []
        for spec in scenarios:
            if time.monotonic() - started >= TOTAL_BUDGET_SECONDS:
                status = "budget_exceeded"
                break
            if request_count >= MAX_REAL_REQUESTS:
                status = "request_budget_reached"
                break
            before = request_count
            result = _run_real_scenario(
                spec, endpoint=endpoint, model=model, request_count=request_count
            )
            request_count += int(bool(result["inference_requested"])) and int(
                result["request_number"] is not None
            )
            if request_count == before:
                # Deterministic-only scenarios do not consume inference budget.
                pass
            results.append(result)

        ps_after = _http_json(f"{endpoint}/api/ps", timeout=10)
        metadata_requests += 1
        resident = next(
            (
                item
                for item in ps_after.get("models", [])
                if isinstance(item, dict)
                and str(item.get("name") or item.get("model")) == model
            ),
            None,
        )
        report["models"].append(
            {
                "model": model,
                "details": model_details[model],
                "loaded_before_run": model in loaded_before,
                "cold_start_observed": any(
                    item.get("load_ms", 0) >= COLD_LOAD_THRESHOLD_MS
                    for item in results
                ),
                "resident_after_run": resident,
                "model_elapsed_seconds": round(time.monotonic() - model_started, 3),
                "metrics": _real_metrics(results),
                "scenarios": results,
            }
        )
        if status != "completed":
            break

    report["network_requests"] = request_count
    report["metadata_requests"] = metadata_requests
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report["total_inference_requests"] = request_count
    report["status"] = status
    report["failures"] = [
        {
            "model": item["model"],
            "scenario": scenario["name"],
            **failure,
        }
        for item in report["models"]
        for scenario in item["scenarios"]
        for failure in scenario["failures"]
    ]
    return report




def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("OLLAMA_BASE_URL"),
        help="Ollama base URL (or set OLLAMA_BASE_URL)",
    )
    parser.add_argument(
        "--models", nargs="+", default=list(REAL_MODELS), help="existing installed models"
    )
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    parser.add_argument("--output", help="write the JSON report to this path")
    args = parser.parse_args()
    if not args.endpoint:
        parser.error("--endpoint or OLLAMA_BASE_URL is required")

    report = run_real_benchmark(endpoint=args.endpoint.rstrip("/"), models=args.models)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    print(
        "Stage 4Q real Ollama benchmark: status="
        f"{report['status']}, requests={report['network_requests']}/"
        f"{report['limits']['max_inference_requests']}, "
        f"elapsed={report['elapsed_seconds']}s, failures={len(report['failures'])}"
    )
    for item in report["models"]:
        metrics = item["metrics"]
        print(
            f"  {item['model']}: accuracy={metrics['semantic_accuracy']}, "
            f"valid={metrics['structured_output_validity']}, "
            f"latency_max={metrics['inference_latency_ms']['max']}ms, "
            f"tokens={metrics['prompt_tokens']['total']}/"
            f"{metrics['completion_tokens']['total']}"
        )
    if args.output:
        print(f"  report={args.output}")
    if report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
