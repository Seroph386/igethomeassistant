"""Deterministic-first router for the offline harness.

The router never gives Ollama executable authority. Model output may only select
a previously presented option or classify the turn; all targets and scripts are
validated locally before a recorded call is made.

Pipeline turns and agent-owned continuation turns are deliberately different:
a Stage 4J sentence trigger can run only on a normal pipeline turn. A future
conversation agent that owns the next turn must explicitly delegate native
commands because sentence triggers and local intents are skipped in that mode.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .capabilities.base import HandlerContext
from .capabilities.lighting import LightingHandler
from .capabilities.registry import CapabilityRegistry
from .contracts import build_classification_system_prompt
from .fake_hass import FakeHass
from .handoff import HandoffTransport, HelperStateHandoffTransport
from .models import (
    AuthorizationBoundary,
    EffectContext,
    Resolution,
    RouteDecision,
    ScriptResponse,
    SessionRecord,
    TargetContext,
    TurnInput,
)
from .ollama_client import FakeOllamaClient
from .session import SessionStore
from .telemetry import TelemetryClock, TelemetryCollector

_NATIVE_HINTS = (
    "turn on ",
    "turn off ",
    "make it brighter",
    "make it dimmer",
    "set the brightness",
)

_DEFAULT_SCRIPTS: dict[str, tuple[str, str]] = {
    "resolve": ("script", "test_light_effect_resolve"),
    "discovery": ("script", "test_light_effect_discovery"),
    "apply": ("script", "test_light_effect_apply"),
    "apply_one": ("script", "test_light_effect_apply_one"),
}


@dataclass
class RouterConfig:
    """Synthetic configuration equivalent to a future config-entry options flow."""

    configured_authorization: AuthorizationBoundary
    script_enforced_authorization: AuthorizationBoundary
    known_targets: dict[str, TargetContext]
    effects: tuple[str, ...]
    scripts: dict[str, tuple[str, str]] = field(default_factory=lambda: dict(_DEFAULT_SCRIPTS))
    max_choices: int = 3
    session_ttl: int = 60
    helper_entity_id: str = "input_text.test_nibbler_handoff"

    ollama_model: str = "test-model"
    ollama_responses: list[dict[str, Any] | None] = field(default_factory=list)
    ollama_num_ctx: int | None = None
    ollama_temperature: float | None = None
    ollama_num_predict: int | None = None
    ollama_keep_alive: str | None = None

    telemetry_clock: TelemetryClock | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RouterConfig:
        targets = {
            label: TargetContext.from_dict(target)
            for label, target in data.get("known_targets", {}).items()
        }
        scripts: dict[str, tuple[str, str]] = {}
        for key, value in data.get("scripts", {}).items():
            if isinstance(value, str) and "." in value:
                domain, service = value.split(".", 1)
            else:
                domain, service = value["domain"], value["service"]
            scripts[key] = (domain, service)

        return cls(
            configured_authorization=AuthorizationBoundary.from_dict(
                data["configured_authorization"]
            ),
            script_enforced_authorization=AuthorizationBoundary.from_dict(
                data["script_enforced_authorization"]
            ),
            known_targets=targets,
            effects=tuple(str(effect) for effect in data.get("effects", ())),
            scripts=scripts or dict(_DEFAULT_SCRIPTS),
            max_choices=int(data.get("max_choices", 3)),
            session_ttl=int(data.get("session_ttl", 60)),
            helper_entity_id=data.get("helper_entity_id", "input_text.test_nibbler_handoff"),
            ollama_model=data.get("ollama_model", "test-model"),
            ollama_responses=list(data.get("ollama_responses", [])),
            ollama_num_ctx=data.get("ollama_num_ctx"),
            ollama_temperature=data.get("ollama_temperature"),
            ollama_num_predict=data.get("ollama_num_predict"),
            ollama_keep_alive=data.get("ollama_keep_alive"),
        )

    def ollama_options(self) -> dict[str, Any]:
        """Return only explicitly configured inference options."""

        options: dict[str, Any] = {}
        if self.ollama_num_ctx is not None:
            options["num_ctx"] = int(self.ollama_num_ctx)
        if self.ollama_temperature is not None:
            options["temperature"] = float(self.ollama_temperature)
        if self.ollama_num_predict is not None:
            options["num_predict"] = int(self.ollama_num_predict)
        return options


class Router:
    """Coordinate handoff, deterministic handlers, sessions and fake inference."""

    def __init__(
        self,
        hass: FakeHass,
        config: RouterConfig,
        *,
        handlers: list[Any] | None = None,
        handoff_transports: list[HandoffTransport] | None = None,
        ollama: FakeOllamaClient | None = None,
        session_store: SessionStore | None = None,
        telemetry_clock: TelemetryClock | None = None,
    ) -> None:
        self.hass = hass
        self.config = config
        self.context = HandlerContext(
            hass=hass,
            configured_authorization=config.configured_authorization,
            script_enforced_authorization=config.script_enforced_authorization,
            known_targets=config.known_targets,
            effects=config.effects,
            scripts=config.scripts,
            config={"max_choices": config.max_choices},
        )
        self.registry = CapabilityRegistry(handlers or [LightingHandler()])
        self.handoff_transports = (
            handoff_transports
            if handoff_transports is not None
            else [HelperStateHandoffTransport(hass, config.helper_entity_id)]
        )
        self.ollama = ollama or FakeOllamaClient(
            model=config.ollama_model,
            responses=config.ollama_responses,
            options=config.ollama_options(),
            keep_alive=config.ollama_keep_alive,
        )
        self.sessions = session_store or SessionStore(config.session_ttl)
        self.telemetry_clock = telemetry_clock or config.telemetry_clock

    async def handle(self, turn: TurnInput) -> RouteDecision:
        telemetry = TelemetryCollector(self.telemetry_clock)
        call_offset = len(self.hass.services.calls)
        notes: list[str] = []

        with telemetry.span("route_total"):
            telemetry.event(f"invocation:{turn.invocation}")
            if turn.agent_owned_continuation:
                telemetry.event("agent_owned_continuation")

            await self.registry.setup(self.context)
            await self.sessions.prune()

            session = await self._initial_session(turn, notes, telemetry)
            with telemetry.span("match"):
                matched = await self.registry.match(turn, session, self.context)

            if matched is not None:
                with telemetry.span("resolve"):
                    decision = await self._handle_capability(
                        turn, session, matched, notes, telemetry
                    )
            else:
                decision = await self._handle_unmatched(turn, session, notes, telemetry)

        decision = replace(
            decision,
            telemetry=telemetry.snapshot(),
            invocation=turn.invocation,
            agent_owned_continuation=turn.agent_owned_continuation,
        )
        return self._with_calls(decision, call_offset)

    async def _initial_session(
        self, turn: TurnInput, notes: list[str], telemetry: TelemetryCollector
    ) -> SessionRecord:
        """Load a Stage 4J handoff only where sentence triggers can run."""

        if turn.invocation != "pipeline" or turn.agent_owned_continuation:
            reason = (
                "agent_owned_continuation"
                if turn.agent_owned_continuation
                else "direct_conversation"
            )
            telemetry.event(f"handoff_skipped:{reason}")
            return await self.sessions.get(turn) or await self.sessions.get_or_create(turn)

        with telemetry.span("handoff"):
            session = await self._load_handoff(turn, notes, telemetry)
        if session is not None:
            return session
        return await self.sessions.get(turn) or await self.sessions.get_or_create(turn)

    async def _load_handoff(
        self, turn: TurnInput, notes: list[str], telemetry: TelemetryCollector
    ) -> SessionRecord | None:
        for transport in self.handoff_transports:
            envelope = await transport.read(turn)
            if envelope is None:
                continue

            if await self.sessions.has_processed(turn, envelope.event_id):
                await transport.clear(turn)
                notes.append("handoff_duplicate")
                telemetry.event("handoff_duplicate")
                return await self.sessions.get(turn) or await self.sessions.get_or_create(turn)

            session = await self.sessions.apply_handoff(turn, envelope)
            if session is not None:
                await transport.clear(turn)
                notes.append(f"handoff_seeded:{envelope.kind}")
                telemetry.event(f"handoff_seeded:{envelope.kind}")
                return session

            await transport.clear(turn)
            notes.append("handoff_mismatch")
            telemetry.event("handoff_mismatch")
        return None

    async def _handle_capability(
        self,
        turn: TurnInput,
        session: SessionRecord,
        matched: tuple[Any, Any],
        notes: list[str],
        telemetry: TelemetryCollector,
    ) -> RouteDecision:
        handler, candidate = matched
        resolution = await handler.resolve(candidate, turn, session, self.context)

        if resolution.status == "pass":
            return RouteDecision(
                route="pass_to_pipeline",
                speech="",
                session_key=session.key,
                notes=tuple(notes),
            )

        if resolution.status == "refuse":
            await self.sessions.record_refusal(session, resolution.reason)
            return RouteDecision(
                route="refuse",
                speech="I can't do that with the configured authorization.",
                session_key=session.key,
                notes=(*notes, resolution.reason),
            )

        if resolution.status == "clarify":
            if resolution.options:
                await self.sessions.set_pending(session, resolution.options)
            return RouteDecision(
                route="clarify",
                speech=resolution.prompt_text or "I need a little more information.",
                continue_conversation=bool(
                    resolution.options and turn.origin.kind != "anonymous"
                ),
                session_key=session.key,
                notes=(*notes, resolution.reason),
            )

        if candidate.action == "discover":
            await self.sessions.set_pending(session, resolution.options)
            return RouteDecision(
                route="deterministic_discover",
                speech=resolution.prompt_text or "Those are the available effects.",
                continue_conversation=bool(
                    resolution.options and turn.origin.kind != "anonymous"
                ),
                session_key=session.key,
                notes=(*notes, "discovery_only"),
            )

        check = await handler.validate(resolution, self.context)
        if not check.compatible:
            await self.sessions.record_refusal(session, check.reason)
            return RouteDecision(
                route="refuse",
                speech="I can't do that with the configured authorization.",
                session_key=session.key,
                notes=(*notes, check.reason),
            )

        with telemetry.span("execute"):
            response = await handler.execute(resolution, self.context)
        return await self._execution_decision(
            turn, session, resolution, response, candidate.action, notes
        )

    async def _execution_decision(
        self,
        turn: TurnInput,
        session: SessionRecord,
        resolution: Resolution,
        response: ScriptResponse,
        action: str,
        notes: list[str],
    ) -> RouteDecision:
        if response.status != "ok":
            if response.status in ("clarify", "unsupported"):
                return RouteDecision(
                    route="clarify",
                    speech=response.message or "I need a little more information.",
                    session_key=session.key,
                    notes=(*notes, f"script_{response.status}"),
                )
            await self.sessions.record_refusal(session, response.message or response.status)
            return RouteDecision(
                route="refuse",
                speech="I can't apply that effect right now.",
                session_key=session.key,
                notes=(*notes, f"script_{response.status}"),
            )

        if resolution.target is not None and resolution.effect_key is not None:
            await self.sessions.record_apply(
                session,
                target=resolution.target,
                effect=EffectContext(
                    requested_text=turn.text,
                    resolved_effect=resolution.effect_key,
                    match_type="deterministic",
                ),
                route=f"deterministic_{action}",
            )

        route = {
            "apply": "deterministic_apply",
            "followup": "deterministic_followup",
        }.get(action, "deterministic_apply")
        return RouteDecision(
            route=route,
            speech=response.message or "Done.",
            session_key=session.key,
            notes=tuple(notes),
            execution_owner="custom",
        )

    async def _handle_unmatched(
        self,
        turn: TurnInput,
        session: SessionRecord,
        notes: list[str],
        telemetry: TelemetryCollector,
    ) -> RouteDecision:
        lowered = turn.text.lower()
        native_hint = any(hint in lowered for hint in _NATIVE_HINTS)

        if native_hint:
            telemetry.event("native_hint")
            if turn.agent_owned_continuation:
                telemetry.event("agent_owned_native_delegate")
                return RouteDecision(
                    route="delegated_native",
                    speech="",
                    session_key=session.key,
                    notes=(*notes, "agent_owned_native_delegate"),
                    execution_owner="native",
                )
            if turn.invocation != "pipeline":
                telemetry.event("direct_no_pipeline")
                return RouteDecision(
                    route="clarify",
                    speech="That looks like a native command. Use the normal assistant pipeline for it.",
                    session_key=session.key,
                    notes=(*notes, "direct_no_pipeline"),
                )
            return RouteDecision(
                route="pass_to_pipeline",
                speech="",
                session_key=session.key,
                notes=(*notes, "native_hint"),
                execution_owner="native",
            )

        if not session.pending_choices or turn.origin.kind == "anonymous":
            return RouteDecision(
                route="clarify",
                speech="I didn't understand that. Please use a full command.",
                continue_conversation=False,
                session_key=session.key,
                notes=tuple(notes),
            )

        capabilities = await self.registry.capabilities(self.context)
        system = build_classification_system_prompt(
            {
                "options": [choice.label for choice in session.pending_choices],
                "targets": list(self.config.known_targets),
            }
        )
        pending = ", ".join(
            f"{choice.index}: {choice.label}" for choice in session.pending_choices
        )
        request = self.ollama.build_request(
            system=system,
            user=f"Original wording: {turn.text}\nPending options: {pending}\nCapabilities: {capabilities}",
        )
        with telemetry.span("ollama"):
            outcome = await self.ollama.classify(request)

        if outcome.error is not None or outcome.response is None:
            return RouteDecision(
                route="clarify",
                speech="I didn't understand that. Please choose from the listed effects.",
                session_key=session.key,
                ollama_requested=True,
                notes=(*notes, outcome.error or "no_response"),
            )

        response = outcome.response
        if response.route == "native_or_unrelated":
            if turn.invocation == "pipeline" and not turn.agent_owned_continuation:
                return RouteDecision(
                    route="pass_to_pipeline",
                    speech="",
                    session_key=session.key,
                    ollama_requested=True,
                    notes=(*notes, "native_or_unrelated"),
                    execution_owner="native",
                )
            return RouteDecision(
                route="clarify",
                speech="Please use the normal assistant pipeline for native commands.",
                session_key=session.key,
                ollama_requested=True,
                notes=(*notes, "direct_no_pipeline"),
            )

        if response.route == "refuse":
            await self.sessions.record_refusal(session, response.reason or "ollama_refused")
            return RouteDecision(
                route="refuse",
                speech="I can't do that.",
                session_key=session.key,
                ollama_requested=True,
                notes=(*notes, "ollama_refuse"),
            )

        if response.route not in ("followup_ordinal", "followup_replace"):
            return RouteDecision(
                route="clarify",
                speech="Please choose one of the listed effects.",
                session_key=session.key,
                ollama_requested=True,
                notes=(*notes, f"ollama_route:{response.route}"),
            )

        choice = self._match_choice(session, response)
        if choice is None or session.last_target is None:
            return RouteDecision(
                route="clarify",
                speech="Please choose one of the listed effects.",
                session_key=session.key,
                ollama_requested=True,
                notes=(*notes, "choice_not_found"),
            )

        resolution = Resolution(
            status="ok",
            target=session.last_target,
            effect_key=choice.effect_key,
            script="apply_one",
        )
        check = self.context.authorization_check()
        if not check.compatible or resolution.target.entity_id not in check.effective_entities:
            await self.sessions.record_refusal(session, check.reason)
            return RouteDecision(
                route="refuse",
                speech="I can't do that with the configured authorization.",
                session_key=session.key,
                ollama_requested=True,
                notes=(*notes, check.reason),
            )

        with telemetry.span("execute"):
            script_response = await self.hass.services.async_call(
                *self.config.scripts["apply_one"],
                target={"entity_id": resolution.target.entity_id},
                data={"effect": choice.effect_key},
            )
        decision = await self._execution_decision(
            turn, session, resolution, script_response, "followup", notes
        )
        return replace(
            decision,
            route="ollama_followup" if decision.route != "refuse" else decision.route,
            ollama_requested=True,
        )

    @staticmethod
    def _match_choice(session: SessionRecord, response: Any) -> Any | None:
        if response.choice_index is not None:
            for choice in session.pending_choices:
                if choice.index == response.choice_index:
                    return choice
        if response.effect_text:
            wanted = response.effect_text.strip().lower()
            for choice in session.pending_choices:
                if choice.label.lower() == wanted or choice.effect_key.lower() == wanted:
                    return choice
        return None

    def _with_calls(self, decision: RouteDecision, call_offset: int) -> RouteDecision:
        calls = tuple(self.hass.services.calls[call_offset:])
        return replace(decision, script_calls=calls or decision.script_calls)
