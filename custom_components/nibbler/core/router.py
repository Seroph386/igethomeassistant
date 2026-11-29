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

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
import re
from typing import Any

from .capabilities.base import HandlerContext
from .capabilities.lighting import LightingHandler
from .capabilities.metadata import EffectMetadataStore
from .capabilities.registry import CapabilityRegistry
from .contracts import build_classification_system_prompt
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
from .responses import summarize_execution
from .response_policy import (
    ResponsePolicyConfig,
    ResponsePolicyContext,
    evaluate_response_policy,
)
from .semantic import FakeSemanticInferenceClient, SemanticInferenceEngine
from .session import SessionStore
from .telemetry import TelemetryClock, TelemetryCollector

_NATIVE_PATTERNS = (
    re.compile(r"\b(turn|switch)\s+(on|off)\b"),
    re.compile(r"\b(brighter|dimmer|brightness)\b"),
    re.compile(r"\bdim\s+(the\s+)?lights?\b"),
    re.compile(r"\b(play|pause|stop|resume)\b"),
    re.compile(
        r"\b(?:do\s+not|don't|never)\s+(?:change|turn|set|make|switch)\b"
    ),
    re.compile(
        r"\b(make|set|turn|change)\s+it\s+"
        r"(blue|red|green|yellow|orange|purple|pink|white|black|gray|grey)\b"
    ),
    re.compile(
        r"\bset\s+(?:the\s+)?(?:colour|color)\s+to\s+"
        r"(blue|red|green|yellow|orange|purple|pink|white|black|gray|grey)\b"
    ),
)


def _is_native_hint(text: str) -> bool:
    """Recognise commands that belong to the native pipeline without inference."""

    lowered = text.lower()
    return any(pattern.search(lowered) for pattern in _NATIVE_PATTERNS)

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
    script_enforced_authorization: AuthorizationBoundary | None
    known_targets: dict[str, TargetContext]
    effects: tuple[str, ...]
    scripts: dict[str, tuple[str, str]] = field(default_factory=lambda: dict(_DEFAULT_SCRIPTS))
    max_choices: int = 3
    session_ttl: int = 60
    helper_entity_id: str = "input_text.test_nibbler_handoff"
    discovery_from_config: bool = False
    resolve_from_config: bool = False
    apply_disabled: bool = False
    read_handoff_on_direct: bool = False
    effect_metadata: EffectMetadataStore | None = None
    device_model: str | None = None
    live_effects: tuple[str, ...] | None = None
    live_effect_provider: Callable[[str], tuple[str, ...] | None] | None = None
    model_provider: Callable[[str], str | None] | None = None
    policy_provider: Callable[[], AuthorizationBoundary | None] | None = None
    label_provider: Callable[[str], frozenset[str] | None] | None = None
    entity_facts_provider: Callable[[str], Any] | None = None
    entity_ids_provider: Callable[[], Sequence[Any]] | None = None
    area_entities_provider: Callable[[str], Any] | None = None
    area_name_provider: Callable[[str], str | None] | None = None
    satellite_area_provider: Callable[[TurnInput], str | None] | None = None
    semantic_client: Any | None = None
    semantic_min_confidence: float = 0.7
    response_policy: ResponsePolicyConfig = field(default_factory=ResponsePolicyConfig)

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
            discovery_from_config=bool(data.get("discovery_from_config", False)),
            resolve_from_config=bool(data.get("resolve_from_config", False)),
            apply_disabled=bool(data.get("apply_disabled", False)),
            read_handoff_on_direct=bool(data.get("read_handoff_on_direct", False)),
            effect_metadata=EffectMetadataStore.from_dicts(
                data.get("effect_metadata", [])
            ),
            device_model=str(data.get("device_model") or "").strip() or None,
            live_effects=(
                tuple(str(effect) for effect in data["live_effects"])
                if "live_effects" in data
                else None
            ),
            ollama_model=data.get("ollama_model", "test-model"),
            ollama_responses=list(data.get("ollama_responses", [])),
            ollama_num_ctx=data.get("ollama_num_ctx"),
            ollama_temperature=data.get("ollama_temperature"),
            ollama_num_predict=data.get("ollama_num_predict"),
            ollama_keep_alive=data.get("ollama_keep_alive"),
            response_policy=ResponsePolicyConfig.from_dict(data.get("response_policy")),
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
        hass: Any,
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
        self.response_policy = config.response_policy
        self.context = HandlerContext(
            hass=hass,
            configured_authorization=config.configured_authorization,
            script_enforced_authorization=config.script_enforced_authorization,
            known_targets=config.known_targets,
            effects=config.effects,
            scripts=config.scripts,
            config={
                "max_choices": config.max_choices,
                "discovery_from_config": config.discovery_from_config,
                "resolve_from_config": config.resolve_from_config,
                "apply_disabled": config.apply_disabled,
            },
            effect_metadata=config.effect_metadata,
            device_model=config.device_model,
            live_effects=config.live_effects,
            live_effect_provider=config.live_effect_provider,
            model_provider=config.model_provider,
            policy_provider=config.policy_provider,
            label_provider=config.label_provider,
            entity_facts_provider=config.entity_facts_provider,
            entity_ids_provider=config.entity_ids_provider,
            area_entities_provider=config.area_entities_provider,
            area_name_provider=config.area_name_provider,
            satellite_area_provider=config.satellite_area_provider,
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
        self.semantic = (
            SemanticInferenceEngine(
                config.semantic_client, min_confidence=config.semantic_min_confidence
            )
            if config.semantic_client is not None
            else None
        )

    def _call_log(self) -> Sequence[Any]:
        """Return the adapter's recorded-call log when it exposes one."""

        calls = getattr(self.hass, "calls", None)
        if calls is None:
            services = getattr(self.hass, "services", None)
            calls = getattr(services, "calls", None)
        if calls is None:
            return ()
        try:
            return tuple(calls)
        except TypeError:
            return ()

    async def handle(self, turn: TurnInput) -> RouteDecision:
        async with self.sessions.turn_lock(turn):
            return await self._handle_locked(turn)

    async def _handle_locked(self, turn: TurnInput) -> RouteDecision:
        telemetry = TelemetryCollector(self.telemetry_clock)
        call_offset = len(self._call_log())
        notes: list[str] = []

        with telemetry.span("route_total"):
            telemetry.event(f"invocation:{turn.invocation}")
            if turn.agent_owned_continuation:
                telemetry.event("agent_owned_continuation")

            await self.registry.setup(self.context)
            await self.sessions.prune()

            session = await self._initial_session(turn, notes, telemetry)
            with telemetry.span("match"):
                native = _is_native_hint(turn.text)
                matched = None if native else await self.registry.match(turn, session, self.context)

            if matched is not None:
                with telemetry.span("resolve"):
                    decision = await self._handle_capability(
                        turn, session, matched, notes, telemetry
                    )
            elif self._semantic_eligible(turn):
                with telemetry.span("semantic"):
                    decision = await self._handle_semantic(
                        turn, session, notes, telemetry
                    )
            else:
                decision = await self._handle_unmatched(turn, session, notes, telemetry)

        snapshot = telemetry.snapshot()
        inference_calls = sum(
            1
            for span in snapshot.spans
            if span.name in {"semantic_inference", "ollama"}
        )
        decision = replace(
            decision,
            telemetry=snapshot,
            invocation=turn.invocation,
            agent_owned_continuation=turn.agent_owned_continuation,
            inference_calls=inference_calls,
        )
        return self._with_calls(decision, call_offset)

    async def _initial_session(
        self, turn: TurnInput, notes: list[str], telemetry: TelemetryCollector
    ) -> SessionRecord:
        """Load a Stage 4J handoff only where sentence triggers can run."""

        direct_without_bridge = (
            turn.invocation != "pipeline" or turn.agent_owned_continuation
        ) and not self.config.read_handoff_on_direct
        if direct_without_bridge:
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
        return await self._decide_resolution(
            turn, session, handler, candidate.action, resolution, notes, telemetry
        )

    def _semantic_eligible(self, turn: TurnInput) -> bool:
        """Permit one bounded proposal only where native/direct paths are safe."""

        if self.semantic is None or turn.agent_owned_continuation:
            return False
        return not _is_native_hint(turn.text)

    @staticmethod
    def _pending_context(session: SessionRecord) -> bool:
        return bool(
            session.pending_choices
            or session.awaiting_followup
            or session.has_valid_context_binding
        )

    @staticmethod
    def _with_semantic(result: Any, decision: RouteDecision) -> RouteDecision:
        return replace(
            decision,
            semantic_requested=True,
            semantic_proposal=(
                result.proposal.to_dict() if result.proposal is not None else None
            ),
            semantic_error=result.error,
            semantic_prompt_chars=result.request.prompt_chars,
            semantic_duration_ms=round(result.duration_ms, 3),
        )

    async def _semantic_facts(self, turn: TurnInput) -> dict[str, Any]:
        area_id: str | None = None
        if self.context.satellite_area_provider is not None:
            try:
                area_id = self.context.satellite_area_provider(turn)
            except (LookupError, TypeError, ValueError, OSError):
                area_id = None
        room_name: str | None = None
        if area_id is not None and self.context.area_name_provider is not None:
            try:
                room_name = self.context.area_name_provider(str(area_id))
            except (LookupError, TypeError, ValueError, OSError):
                room_name = None
        return self.context.semantic_facts("lighting", area_id=area_id), room_name

    async def _handle_semantic(
        self,
        turn: TurnInput,
        session: SessionRecord,
        notes: list[str],
        telemetry: TelemetryCollector,
    ) -> RouteDecision:
        """Treat model output as a proposal; only host facts can make it actionable."""

        facts, room_name = await self._semantic_facts(turn)
        capabilities = facts.get("capabilities", {})
        targets = facts.get("targets", ())
        with telemetry.span("semantic_inference"):
            result = await self.semantic.propose(
                text=turn.text,
                capabilities=capabilities,
                targets=targets,
                room_name=room_name,
            )
        telemetry.event("semantic_requested")

        if result.error is not None or result.proposal is None:
            notes.append(f"semantic_error:{result.error or 'no_proposal'}")
            telemetry.event("semantic_failed")
            # No second provider call is allowed after a failed proposal. A
            # provider failure must also not consume stale follow-up context.
            await self.sessions.disarm(session)
            decision = RouteDecision(
                route="clarify",
                speech="I didn't understand that. Please use a full command.",
                session_key=session.key,
                notes=tuple(notes),
            )
            return self._with_semantic(result, decision)

        proposal = result.proposal
        notes.append(f"semantic_intent:{proposal.intent}")
        telemetry.event(f"semantic_intent:{proposal.intent}")

        if proposal.intent == "native":
            decision = await self._native_semantic_decision(turn, session, notes, telemetry)
            return self._with_semantic(result, decision)

        if self._pending_context(session):
            # Pending choices remain governed by the Stage 4O ordinal/replace
            # gate. A semantic proposal cannot replace a displayed choice, and
            # a second provider call would violate the one-call budget.
            await self.sessions.disarm(session)
            notes.append("semantic_pending_context_clarified")
            telemetry.event("semantic_pending_context_clarified")
            decision = RouteDecision(
                route="clarify",
                speech="I need a little more information.",
                session_key=session.key,
                notes=tuple(notes),
            )
            return self._with_semantic(result, decision)

        if proposal.intent in ("clarify", "refuse"):
            if proposal.intent == "refuse":
                await self.sessions.record_refusal(session, proposal.reason or "semantic_refusal")
            else:
                await self.sessions.disarm(session)
            route = "refuse" if proposal.intent == "refuse" else "clarify"
            speech = (
                "I can't do that with the configured authorization."
                if route == "refuse"
                else "I need a little more information."
            )
            decision = RouteDecision(
                route=route, speech=speech, session_key=session.key, notes=tuple(notes)
            )
            return self._with_semantic(result, decision)

        handler = next(
            (item for item in self.registry.handlers if item.id == proposal.capability),
            None,
        )
        if handler is None or not hasattr(handler, "resolve_proposal"):
            await self.sessions.disarm(session)
            notes.append("semantic_capability_unavailable")
            decision = RouteDecision(
                route="clarify",
                speech="I can't help with that capability yet.",
                session_key=session.key,
                notes=tuple(notes),
            )
            return self._with_semantic(result, decision)

        notes.append(
            "semantic_target_context" if proposal.uses_context else "semantic_target_explicit"
        )
        if proposal.match_type != "none":
            notes.append(f"semantic_value_{proposal.match_type}")
        resolution = await handler.resolve_proposal(
            proposal, turn, session, self.context
        )
        decision = await self._decide_resolution(
            turn, session, handler, proposal.intent, resolution, notes, telemetry
        )
        return self._with_semantic(result, decision)

    async def _native_semantic_decision(
        self,
        turn: TurnInput,
        session: SessionRecord,
        notes: list[str],
        telemetry: TelemetryCollector,
    ) -> RouteDecision:
        await self.sessions.disarm(session)
        telemetry.event("semantic_native")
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
            notes=(*notes, "semantic_native"),
            execution_owner="native",
        )

    async def _decide_resolution(
        self,
        turn: TurnInput,
        session: SessionRecord,
        handler: Any,
        action: str,
        resolution: Resolution,
        notes: list[str],
        telemetry: TelemetryCollector,
    ) -> RouteDecision:
        if resolution.clear_context:
            # A fresh explicit or equipment-derived target supersedes any older
            # displayed choice. It never executes from stale context.
            await self.sessions.disarm(session)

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
                speech=("Applying effects is disabled." if resolution.reason == "apply_disabled"
                        else "I can't do that with the configured authorization."),
                session_key=session.key,
                notes=(*notes, resolution.reason),
            )

        if resolution.status == "clarify":
            await self.sessions.disarm(session)
            if resolution.target is not None:
                await self.sessions.record_target(session, resolution.target)
            if resolution.options:
                await self.sessions.set_pending(
                    session, resolution.options, resolution.target
                )
            return RouteDecision(
                route="clarify",
                speech=resolution.prompt_text or "I need a little more information.",
                continue_conversation=bool(
                    resolution.options and turn.origin.kind != "anonymous"
                ),
                session_key=session.key,
                notes=(*notes, resolution.reason),
            )

        if action == "discover":
            if resolution.target is not None:
                await self.sessions.record_target(session, resolution.target)
            await self.sessions.set_pending(
                session, resolution.options, resolution.target
            )
            return RouteDecision(
                route="deterministic_discover",
                speech=resolution.prompt_text or "Those are the available effects.",
                continue_conversation=bool(
                    resolution.options and turn.origin.kind != "anonymous"
                ),
                session_key=session.key,
                notes=(*notes, "discovery_only"),
            )

        return await self._execute_validated(
            turn, session, handler, resolution, action, notes, telemetry
        )

    async def _execute_validated(self, turn, session, handler, resolution, action, notes, telemetry) -> RouteDecision:
        if self.config.apply_disabled:
            await self.sessions.record_refusal(session, "apply_disabled")
            return RouteDecision(route="refuse", speech="Applying effects is disabled in this integration foundation.",
                                 session_key=session.key, notes=(*notes, "apply_disabled"))
        needs_reservation = action == "followup" or (
            action == "apply" and session.has_valid_context_binding
        )
        if needs_reservation and (turn.origin.kind != "user" or
                not await self.sessions.reserve(session, resolution.effect_key)):
            await self.sessions.record_refusal(session, "choice unavailable")
            return RouteDecision(route="refuse", speech="Please request a new list.", session_key=session.key)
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
            turn, session, resolution, response, action, notes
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
        summary = summarize_execution(response)
        derived = summary.speech()

        if response.status in ("clarify", "unsupported"):
            return RouteDecision(
                route="clarify",
                speech=derived or response.message or "I need a little more information.",
                session_key=session.key,
                notes=(*notes, f"script_{response.status}"),
            )
        if response.status not in ("ok", "partial"):
            await self.sessions.record_refusal(session, response.message or response.status)
            return RouteDecision(
                route="refuse",
                speech=derived or "I can't apply that effect right now.",
                session_key=session.key,
                notes=(*notes, f"script_{response.status}"),
            )
        if summary.has_structured_rows and not summary.succeeded:
            # A script can report "ok" or "partial" while every physical member
            # was skipped. That is not a successful application.
            await self.sessions.record_refusal(
                session, derived or response.message or "no accepted targets"
            )
            return RouteDecision(
                route="refuse",
                speech=derived or "I can't apply that effect right now.",
                session_key=session.key,
                notes=(*notes, "script_no_accepted_target"),
            )

        if resolution.target is not None and resolution.effect_key is not None:
            await self.sessions.record_apply(
                session,
                target=resolution.target,
                effect=EffectContext(
                    requested_text=turn.text,
                    resolved_effect=resolution.effect_key,
                    match_type=resolution.match_type or "deterministic",
                ),
                route=f"deterministic_{action}",
            )

        route = {
            "apply": "deterministic_apply",
            "followup": "deterministic_followup",
        }.get(action, "deterministic_apply")
        notes = [*notes] if response.status != "partial" else [*notes, "script_partial"]
        decision = RouteDecision(
            route=route,
            speech=derived or response.message or "Done.",
            session_key=session.key,
            notes=tuple(notes),
            execution_owner="custom",
        )
        if self.response_policy.mode == "verbose":
            return decision
        policy_context = ResponsePolicyContext(
            satellite_area_provider=self.config.satellite_area_provider,
            entity_facts_provider=self.config.entity_facts_provider,
            area_entities_provider=self.config.area_entities_provider,
        )
        mode, evidence = evaluate_response_policy(
            config=self.response_policy,
            context=policy_context,
            turn=turn,
            action=action,
            response=response,
            decision=decision,
            known_targets=self.config.known_targets,
        )
        if mode == "silent_same_area_observable_success":
            speech = ""
        elif mode == "concise_success":
            speech = self.response_policy.concise_success
        else:
            speech = decision.speech
        return replace(
            decision,
            speech=speech,
            response_mode=mode,
            response_policy_evidence=evidence,
        )

    async def _handle_unmatched(
        self,
        turn: TurnInput,
        session: SessionRecord,
        notes: list[str],
        telemetry: TelemetryCollector,
    ) -> RouteDecision:
        lowered = turn.text.lower()
        native_hint = _is_native_hint(turn.text)

        if native_hint:
            await self.sessions.disarm(session)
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

        if not session.single_use_token or turn.origin.kind != "user":
            return RouteDecision(
                route="clarify",
                speech="I didn't understand that. Please use a full command.",
                continue_conversation=False,
                session_key=session.key,
                notes=tuple(notes),
            )

        # Only a locally recognized affirmative request for a displayed choice
        # can become actionable. A model response cannot supply that intent.
        requested = re.fullmatch(r"(?:please )?(?:use|select|choose|apply) (.+?)[.!]?", lowered.strip())
        intended = [c for c in session.pending_choices if requested and requested[1] in
                    (c.label.casefold(), c.effect_key.casefold())]
        if len(intended) != 1:
            await self.sessions.disarm(session)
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
            await self.sessions.disarm(session)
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
        if (choice is None or intended != [choice] or response.confidence < 0.8
                or response.target_text or session.last_target is None
                or response.route != "followup_replace"
                or (response.effect_text and response.effect_text.casefold() not in
                    (choice.label.casefold(), choice.effect_key.casefold()))
                or (response.choice_index is not None and response.choice_index != choice.index)):
            await self.sessions.disarm(session)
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
        handler = next((h for h in self.registry.handlers if h.id == "lighting"), None)
        if handler is None:
            return RouteDecision(route="clarify", speech="Lighting unavailable.", ollama_requested=True)
        decision = await self._execute_validated(
            turn, session, handler, resolution, "followup", notes, telemetry
        )
        return replace(
            decision,
            route="ollama_followup" if decision.execution_owner == "custom" else decision.route,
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
        calls = self._call_log()[call_offset:]
        return replace(decision, script_calls=tuple(calls) or decision.script_calls)
