"""Offline replay runner for synthetic conversation fixtures.

The runner records service calls through FakeHass and asserts routing outcomes.
It performs no network requests, no Home Assistant calls and no device actions.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .contracts import validate_handoff_payload
from .fake_hass import FakeHass
from .handoff import (
    HandoffTransport,
    HelperStateHandoffTransport,
    Stage4JOutcomeEventTransport,
)
from .models import (
    Choice,
    HandoffEnvelope,
    ScriptResponse,
    SessionRecord,
    TargetContext,
    TurnInput,
)
from .router import Router, RouterConfig
from .session import SessionStore
from .stage4j import Stage4JOutcomeSimulator


@dataclass
class ReplayResult:
    name: str
    passed: bool
    failures: tuple[str, ...] = ()
    decision: dict[str, Any] = field(default_factory=dict)
    session: dict[str, Any] | None = None
    ollama_requests: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "failures": list(self.failures),
            "decision": self.decision,
            "session": self.session,
            "ollama_requests": list(self.ollama_requests),
        }


def _fresh_timestamp(seconds: int) -> str:
    now = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return now.isoformat(timespec="seconds").replace("+00:00", "Z")


def _fresh_envelope(data: dict[str, Any], ttl_seconds: int = 60) -> HandoffEnvelope:
    payload = dict(data)
    payload["created_at"] = _fresh_timestamp(-1)
    payload["expires_at"] = _fresh_timestamp(ttl_seconds)
    return validate_handoff_payload(payload)


def _fresh_session(data: dict[str, Any]) -> SessionRecord:
    payload = dict(data)
    payload["created_at"] = _fresh_timestamp(-1)
    payload["expires_at"] = _fresh_timestamp(60)
    return SessionRecord.from_dict(payload)


def _register_script_responses(
    hass: FakeHass, config: RouterConfig, fixture: dict[str, Any]
) -> None:
    for key, (domain, service) in config.scripts.items():
        hass.services.register_response(
            domain,
            service,
            ScriptResponse(
                status="unavailable", message=f"no fixture response for {key}"
            ),
        )

    responses = fixture.get("script_responses", {})
    for key, response_data in responses.items():
        if "." in key and key.split(".", 1)[0] in {"script", "light", "switch"}:
            domain, service = key.split(".", 1)
        elif key in config.scripts:
            domain, service = config.scripts[key]
        else:
            raise ValueError(f"unknown script response key: {key}")
        hass.services.register_response(domain, service, ScriptResponse.from_dict(response_data))


def _stage4j_envelopes(
    turn: TurnInput, fixture: dict[str, Any], ttl_seconds: int
) -> list[HandoffEnvelope]:
    if "stage4j_outcome" not in fixture:
        return []

    spec = fixture["stage4j_outcome"]
    simulator = Stage4JOutcomeSimulator(
        transport=_NullTransport(), ttl_seconds=max(1, ttl_seconds)
    )
    kind = spec["kind"]
    event_id = spec.get("event_id")

    if kind == "command":
        target = TargetContext.from_dict(spec["target"])
        envelope = simulator.command_envelope(
            turn,
            target,
            spec["effect"],
            requested_text=spec.get("requested_text", turn.text),
            event_id=event_id,
        )
    elif kind == "clarification":
        target = TargetContext.from_dict(spec["target"])
        options = tuple(Choice.from_dict(item) for item in spec["options"])
        envelope = simulator.clarification_envelope(
            turn,
            target,
            options,
            prompt_text=spec["prompt_text"],
            event_id=event_id,
        )
    elif kind == "refusal":
        envelope = simulator.refusal_envelope(
            turn, spec["reason"], event_id=event_id
        )
    else:
        raise ValueError(f"unknown simulated Stage 4J outcome kind: {kind}")

    if ttl_seconds <= 0:
        object.__setattr__(envelope, "expires_at", _fresh_timestamp(ttl_seconds))
    return [envelope]


class _NullTransport:
    """No-op transport used only to build synthetic envelopes."""

    async def write(self, envelope: HandoffEnvelope) -> None:
        return None

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        return None

    async def clear(self, turn: TurnInput) -> None:
        return None


def _make_transports(
    hass: FakeHass, fixture: dict[str, Any], config: RouterConfig
) -> list[HandoffTransport]:
    kind = fixture.get("handoff_transport", "helper")
    if kind == "helper":
        return [HelperStateHandoffTransport(hass, config.helper_entity_id)]
    if kind == "event":
        return [Stage4JOutcomeEventTransport(hass)]
    if kind == "none":
        return []
    raise ValueError(f"unknown handoff transport: {kind}")


def _session_value(session: SessionRecord | None, field_name: str) -> Any:
    if session is None:
        return None
    if field_name == "last_target_entity":
        return session.last_target.entity_id if session.last_target else None
    if field_name == "last_effect_key":
        return session.last_effect.resolved_effect if session.last_effect else None
    if field_name == "last_effect":
        return session.last_effect.to_dict() if session.last_effect else None
    if field_name == "pending_count":
        return len(session.pending_choices)
    if field_name == "pending_labels":
        return [choice.label for choice in session.pending_choices]
    if field_name == "pending_effect_keys":
        return [choice.effect_key for choice in session.pending_choices]
    if field_name == "processed_event_count":
        return len(session.processed_events)
    return getattr(session, field_name, None)


async def run_fixture(path: Path) -> ReplayResult:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    if fixture.get("synthetic") is not True:
        raise ValueError(f"fixture is not marked synthetic: {path}")

    name = fixture.get("name", path.stem)
    turn = TurnInput.from_dict(fixture["turn"])
    config = RouterConfig.from_dict(fixture["config"])
    hass = FakeHass()
    # Stage 4M's fixture catalogs model the *available simulated device*.
    # Populate its state here, not a configured-list fallback in the router.
    for target in config.known_targets.values():
        hass.states.set(target.entity_id, "off", {"effect_list": list(config.effects)})
    def live_effects(entity_id: str) -> tuple[str, ...] | None:
        state = hass.states.get(entity_id)
        if state is None or state.state not in ("on", "off"):
            return None
        return tuple(state.attributes["effect_list"])
    config.live_effect_provider = live_effects
    policy = config.script_enforced_authorization
    labels = {policy.source_id: policy.entity_ids}
    config.policy_provider = lambda: policy
    config.label_provider = labels.get

    _register_script_responses(hass, config, fixture)
    sessions = SessionStore(config.session_ttl)
    for seeded in fixture.get("seed_sessions", []):
        await sessions.seed(_fresh_session(seeded))

    transports = _make_transports(hass, fixture, config)
    ttl = int(fixture.get("handoff_ttl", 60))
    envelopes: list[HandoffEnvelope] = []
    if "handoff" in fixture:
        envelopes.append(_fresh_envelope(fixture["handoff"], ttl))
    envelopes.extend(_stage4j_envelopes(turn, fixture, ttl))

    if transports and envelopes:
        copies = max(1, int(fixture.get("handoff_copies", 1)))
        for envelope in envelopes:
            for _ in range(copies):
                await transports[0].write(envelope)
    if fixture.get("drop_events") and transports and hasattr(transports[0], "drop_pending"):
        transports[0].drop_pending()  # type: ignore[attr-defined]
    if fixture.get("restart_before_turn"):
        sessions = SessionStore(config.session_ttl)

    router = Router(
        hass,
        config,
        handoff_transports=transports,
        session_store=sessions,
    )
    decision = await router.handle(turn)
    session = await sessions.get(turn)

    failures: list[str] = []
    expected = fixture.get("expected", {})

    if "route" in expected and decision.route != expected["route"]:
        failures.append(f"route: expected {expected['route']!r}, got {decision.route!r}")
    if "ollama_requested" in expected and decision.ollama_requested != expected["ollama_requested"]:
        failures.append(
            f"ollama_requested: expected {expected['ollama_requested']}, got {decision.ollama_requested}"
        )
    if (
        "continue_conversation" in expected
        and decision.continue_conversation != expected["continue_conversation"]
    ):
        failures.append(
            "continue_conversation: expected "
            f"{expected['continue_conversation']}, got {decision.continue_conversation}"
        )
    if "execution_owner" in expected and decision.execution_owner != expected["execution_owner"]:
        failures.append(
            f"execution_owner: expected {expected['execution_owner']!r}, "
            f"got {decision.execution_owner!r}"
        )
    if "script_call_count" in expected and len(decision.script_calls) != expected["script_call_count"]:
        failures.append(
            f"script_call_count: expected {expected['script_call_count']}, "
            f"got {len(decision.script_calls)}"
        )

    actual_calls = [call.to_dict() for call in decision.script_calls]
    for wanted in expected.get("script_calls", []):
        if not any(
            all(actual.get(key) == value for key, value in wanted.items())
            for actual in actual_calls
        ):
            failures.append(f"missing script call: {wanted}")

    for forbidden in expected.get("no_script_services", []):
        if any(
            call["domain"] == forbidden["domain"] and call["service"] == forbidden["service"]
            for call in actual_calls
        ):
            failures.append(f"forbidden script call: {forbidden}")

    for domain in expected.get("no_domains", []):
        if any(call.domain == domain for call in decision.script_calls):
            failures.append(f"forbidden service domain: {domain}")

    for event_name in expected.get("telemetry_events", []):
        if event_name not in decision.telemetry.events:
            failures.append(f"missing telemetry event: {event_name}")
    for span_name in expected.get("telemetry_spans", []):
        if span_name not in {span.name for span in decision.telemetry.spans}:
            failures.append(f"missing telemetry span: {span_name}")

    requests = [request.to_dict() for request in router.ollama.recorded()]
    if "ollama_model" in expected:
        actual = requests[0]["model"] if requests else None
        if actual != expected["ollama_model"]:
            failures.append(f"ollama model: expected {expected['ollama_model']!r}, got {actual!r}")
    for key, value in expected.get("ollama_options", {}).items():
        actual = requests[0]["options"].get(key) if requests else None
        if actual != value:
            failures.append(f"ollama option {key}: expected {value!r}, got {actual!r}")
    if "ollama_keep_alive" in expected:
        actual = requests[0]["keep_alive"] if requests else None
        if actual != expected["ollama_keep_alive"]:
            failures.append(
                f"ollama keep_alive: expected {expected['ollama_keep_alive']!r}, got {actual!r}"
            )

    for field_name, wanted in expected.get("session", {}).items():
        actual = _session_value(session, field_name)
        if actual != wanted:
            failures.append(f"session.{field_name}: expected {wanted!r}, got {actual!r}")

    return ReplayResult(
        name=name,
        passed=not failures,
        failures=tuple(failures),
        decision=decision.to_dict(),
        session=session.to_dict() if session else None,
        ollama_requests=tuple(requests),
    )


async def run_directory(directory: Path) -> list[ReplayResult]:
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise ValueError(f"no fixtures found in {directory}")
    return [await run_fixture(path) for path in paths]


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay synthetic Nibbler harness fixtures")
    parser.add_argument(
        "fixtures",
        nargs="?",
        default=str(Path(__file__).parent / "fixtures"),
        help="fixture JSON file or directory",
    )
    args = parser.parse_args()
    target = Path(args.fixtures)

    async def _run() -> list[ReplayResult]:
        if target.is_dir():
            return await run_directory(target)
        return [await run_fixture(target)]

    results = asyncio.run(_run())
    for result in results:
        status = "PASS" if result.passed else "FAIL"
        print(f"{status} {result.name}")
        for failure in result.failures:
            print(f"  - {failure}")
    passed = sum(1 for result in results if result.passed)
    print(f"{passed}/{len(results)} fixtures passed")
    return 0 if all(result.passed for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
