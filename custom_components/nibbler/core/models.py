"""Synthetic data contracts for the offline harness.

Every model in this module is deliberately independent of Home Assistant
internals. It mirrors the shape of the runtime contracts closely enough to
exercise routing decisions without importing or contacting Home Assistant.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

ALLOWED_ROUTES = (
    "lighting_apply",
    "lighting_discover",
    "followup_ordinal",
    "followup_replace",
    "native_or_unrelated",
    "clarify",
    "refuse",
)

SCRIPT_STATUSES = (
    "ok",
    "partial",
    "clarify",
    "unauthorized",
    "unavailable",
    "unsupported",
    "error",
)

INVOCATIONS = ("pipeline", "direct_conversation", "unknown")
HANDOFF_KINDS = ("command", "discovery", "clarification", "refusal")
EXECUTION_OWNERS = ("none", "native", "custom")
TARGET_SOURCES = ("explicit", "satellite", "configured", "handoff", "stage4j")


class ContractError(ValueError):
    """Raised when a synthetic contract object is invalid."""


def _require_text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{field_name} must be a non-empty string")
    return value


def _parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ContractError(f"invalid timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ContractError(f"timestamp must include a timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _expires_iso(seconds: int, *, now: datetime | None = None) -> str:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return (current + timedelta(seconds=seconds)).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Origin:
    """Caller/origin binding used to isolate contextual state."""

    kind: Literal["satellite", "user", "device", "anonymous"]
    id: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("satellite", "user", "device", "anonymous"):
            raise ContractError(f"unsupported origin kind: {self.kind!r}")
        if self.kind != "anonymous" and not self.id:
            raise ContractError(f"{self.kind} origin requires an id")

    @property
    def key(self) -> str:
        return "anonymous" if self.kind == "anonymous" else f"{self.kind}:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Origin:
        return cls(kind=data["kind"], id=data.get("id"))


@dataclass(frozen=True)
class TurnInput:
    """Offline equivalent of ConversationInput plus an explicit origin."""

    text: str
    conversation_id: str
    origin: Origin
    language: str = "en"
    device_id: str | None = None
    satellite_id: str | None = None
    context_user_id: str | None = None
    invocation: Literal["pipeline", "direct_conversation", "unknown"] = "pipeline"
    agent_owned_continuation: bool = False

    def __post_init__(self) -> None:
        _require_text(self.text, "text")
        _require_text(self.conversation_id, "conversation_id")
        _require_text(self.language, "language")
        if self.invocation not in INVOCATIONS:
            raise ContractError(f"unsupported invocation: {self.invocation!r}")

    @property
    def equipment_key(self) -> str:
        """Originating hardware only; never evidence of a speaker identity."""

        parts = []
        if self.satellite_id:
            parts.append(f"satellite:{self.satellite_id}")
        if self.device_id:
            parts.append(f"device:{self.device_id}")
        return "|".join(parts) or "-"

    @property
    def caller_key(self) -> str:
        """Authenticated Home Assistant caller identity, if one was attested."""

        if not self.context_user_id:
            return "-"
        return f"user:{self.context_user_id}"

    @property
    def session_key(self) -> tuple[str, str, str, str]:
        """Separate conversation, speaker, equipment and caller identities."""

        return (
            self.conversation_id,
            self.origin.key,
            self.equipment_key,
            self.caller_key,
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["origin"] = self.origin.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TurnInput:
        return cls(
            text=data["text"],
            conversation_id=data["conversation_id"],
            origin=Origin.from_dict(data["origin"]),
            language=data.get("language", "en"),
            device_id=data.get("device_id"),
            satellite_id=data.get("satellite_id"),
            context_user_id=data.get("context_user_id"),
            invocation=data.get("invocation", "pipeline"),
            agent_owned_continuation=bool(data.get("agent_owned_continuation", False)),
        )


@dataclass(frozen=True)
class Choice:
    """A single-use numbered option shown to a caller."""

    index: int
    label: str
    effect_key: str

    def __post_init__(self) -> None:
        if self.index < 1:
            raise ContractError("choice index must be >= 1")
        _require_text(self.label, "label")
        _require_text(self.effect_key, "effect_key")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Choice:
        return cls(index=int(data["index"]), label=data["label"], effect_key=data["effect_key"])


@dataclass(frozen=True)
class TargetContext:
    """Resolved target accepted during an earlier turn."""

    entity_id: str
    friendly_name: str
    source: Literal["explicit", "satellite", "configured", "handoff"]
    original_text: str
    accepted_at: str = field(default_factory=_now_iso)

    def __post_init__(self) -> None:
        _require_text(self.entity_id, "entity_id")
        _require_text(self.friendly_name, "friendly_name")
        _require_text(self.original_text, "original_text")
        if self.source not in TARGET_SOURCES:
            raise ContractError(f"unsupported target source: {self.source!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TargetContext:
        return cls(
            entity_id=data["entity_id"],
            friendly_name=data["friendly_name"],
            source=data["source"],
            original_text=data["original_text"],
            accepted_at=data.get("accepted_at", _now_iso()),
        )


@dataclass(frozen=True)
class EffectContext:
    """Effect accepted during an earlier turn."""

    requested_text: str
    resolved_effect: str
    match_type: str
    accepted_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EffectContext:
        return cls(
            requested_text=data["requested_text"],
            resolved_effect=data["resolved_effect"],
            match_type=data["match_type"],
            accepted_at=data.get("accepted_at", _now_iso()),
        )


@dataclass
class SessionRecord:
    """Short-lived, caller-isolated contextual state."""

    conversation_id: str
    origin_key: str
    created_at: str
    expires_at: str
    schema_version: int = 1
    awaiting_followup: bool = False
    single_use_token: str | None = None
    last_target: TargetContext | None = None
    last_effect: EffectContext | None = None
    # last_target is display history only. Actionability requires a bound token
    # plus an explicitly bound target; native commands clear the binding.
    actionable_target: TargetContext | None = None
    handoff_binding: bool = False
    pending_choices: tuple[Choice, ...] = ()
    refusal_memory: str | None = None
    last_route: str | None = None
    processed_events: tuple[str, ...] = ()
    last_event_id: str | None = None
    equipment_key: str = "-"
    caller_key: str = "-"

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (
            self.conversation_id,
            self.origin_key,
            self.equipment_key,
            self.caller_key,
        )

    @property
    def has_valid_context_binding(self) -> bool:
        """Return whether a target is still bound to this caller and equipment."""

        choices_binding = bool(
            self.single_use_token
            and self.awaiting_followup
            and self.pending_choices
            and self.actionable_target is not None
        )
        return choices_binding or bool(
            self.handoff_binding and self.actionable_target is not None
        )

    def is_expired(self, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return _parse_time(self.expires_at) <= current

    def touch(self, ttl_seconds: int, *, now: datetime | None = None) -> None:
        self.expires_at = _expires_iso(ttl_seconds, now=now)

    def consume_choice(self) -> None:
        self.pending_choices = ()
        self.awaiting_followup = False
        self.single_use_token = None
        self.actionable_target = None
        self.handoff_binding = False

    def invalidate(self, reason: str) -> None:
        """Remove all actionable context after a refusal or authorization failure."""

        self.last_target = None
        self.last_effect = None
        self.consume_choice()
        self.refusal_memory = reason

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "conversation_id": self.conversation_id,
            "origin_key": self.origin_key,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "awaiting_followup": self.awaiting_followup,
            "single_use_token": self.single_use_token,
            "last_target": self.last_target.to_dict() if self.last_target else None,
            "last_effect": self.last_effect.to_dict() if self.last_effect else None,
            "actionable_target": (
                self.actionable_target.to_dict() if self.actionable_target else None
            ),
            "handoff_binding": self.handoff_binding,
            "pending_choices": [choice.to_dict() for choice in self.pending_choices],
            "refusal_memory": self.refusal_memory,
            "last_route": self.last_route,
            "processed_events": list(self.processed_events),
            "last_event_id": self.last_event_id,
            "equipment_key": self.equipment_key,
            "caller_key": self.caller_key,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionRecord:
        target = data.get("last_target")
        effect = data.get("last_effect")
        resolved_target = TargetContext.from_dict(target) if target else None
        choices = tuple(Choice.from_dict(item) for item in data.get("pending_choices", []))
        actionable = data.get("actionable_target")
        if actionable:
            actionable_target = TargetContext.from_dict(actionable)
        elif choices and resolved_target:
            # Legacy Stage 4M fixtures stored displayed targets without a
            # separate actionable binding. Preserve their replay semantics.
            actionable_target = resolved_target
        else:
            actionable_target = None
        return cls(
            conversation_id=data["conversation_id"],
            origin_key=data["origin_key"],
            created_at=data.get("created_at", _now_iso()),
            expires_at=data.get("expires_at", _expires_iso(60)),
            schema_version=int(data.get("schema_version", 1)),
            awaiting_followup=bool(data.get("awaiting_followup", False)),
            single_use_token=data.get("single_use_token"),
            last_target=resolved_target,
            last_effect=EffectContext.from_dict(effect) if effect else None,
            actionable_target=actionable_target,
            handoff_binding=bool(data.get("handoff_binding", False)),
            pending_choices=choices,
            refusal_memory=data.get("refusal_memory"),
            last_route=data.get("last_route"),
            processed_events=tuple(str(item) for item in data.get("processed_events", [])),
            last_event_id=data.get("last_event_id"),
            equipment_key=str(data.get("equipment_key") or "-"),
            caller_key=str(data.get("caller_key") or "-"),
        )


@dataclass(frozen=True)
class HandoffEnvelope:
    """Structured Stage 4J outcome produced by a deterministic turn.

    This is a transport contract only. It contains no executable authority, no
    service names and no authorization grant. It is accepted only when the
    conversation ID and caller/origin key both match, and every downstream
    execution is authorized again by the existing scripts.
    """

    kind: Literal["command", "discovery", "clarification", "refusal"]
    conversation_id: str
    origin_key: str
    prompt_text: str
    equipment_key: str = "-"
    caller_key: str = "-"
    event_id: str = field(default_factory=lambda: uuid4().hex)
    target: TargetContext | None = None
    accepted_effect: EffectContext | None = None
    options: tuple[Choice, ...] = ()
    reason: str = ""
    created_at: str = field(default_factory=_now_iso)
    expires_at: str = field(default_factory=lambda: _expires_iso(60))
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ContractError(f"unsupported handoff schema: {self.schema_version}")
        if self.kind not in HANDOFF_KINDS:
            raise ContractError(f"unsupported handoff kind: {self.kind!r}")
        _require_text(self.conversation_id, "conversation_id")
        _require_text(self.origin_key, "origin_key")
        _require_text(self.prompt_text, "prompt_text")
        _require_text(self.event_id, "event_id")

        if self.kind == "command":
            if self.target is None or self.accepted_effect is None:
                raise ContractError("command handoff needs a target and accepted effect")
            if self.options:
                raise ContractError("command handoff cannot carry pending choices")
        elif self.kind in ("discovery", "clarification"):
            if self.target is None:
                raise ContractError(f"{self.kind} handoff needs a target")
            if self.accepted_effect is not None:
                raise ContractError(f"{self.kind} handoff cannot carry an accepted effect")
        else:
            if self.target is not None or self.accepted_effect is not None or self.options:
                raise ContractError("refusal handoff cannot carry actionable context")
            _require_text(self.reason, "reason")

    def matches(self, turn: TurnInput) -> bool:
        return (
            (
                self.conversation_id,
                self.origin_key,
                self.equipment_key,
                self.caller_key,
            )
            == turn.session_key
            and not self.is_expired()
        )

    def is_expired(self, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return _parse_time(self.expires_at) <= current

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": self.kind,
            "event_id": self.event_id,
            "conversation_id": self.conversation_id,
            "origin_key": self.origin_key,
            "equipment_key": self.equipment_key,
            "caller_key": self.caller_key,
            "prompt_text": self.prompt_text,
            "target": self.target.to_dict() if self.target else None,
            "accepted_effect": (
                self.accepted_effect.to_dict() if self.accepted_effect else None
            ),
            "options": [choice.to_dict() for choice in self.options],
            "reason": self.reason,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }

    def to_json(self) -> str:
        import json

        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HandoffEnvelope:
        target = data.get("target")
        effect = data.get("accepted_effect")
        return cls(
            kind=data["kind"],
            conversation_id=data["conversation_id"],
            origin_key=data["origin_key"],
            equipment_key=str(data.get("equipment_key") or "-"),
            caller_key=str(data.get("caller_key") or "-"),
            prompt_text=data["prompt_text"],
            event_id=data.get("event_id", uuid4().hex),
            target=TargetContext.from_dict(target) if target else None,
            accepted_effect=EffectContext.from_dict(effect) if effect else None,
            options=tuple(Choice.from_dict(item) for item in data.get("options", [])),
            reason=data.get("reason", ""),
            created_at=data.get("created_at", _now_iso()),
            expires_at=data.get("expires_at", _expires_iso(60)),
            schema_version=int(data.get("schema_version", 1)),
        )

    @classmethod
    def from_json(cls, value: str) -> HandoffEnvelope:
        import json

        return cls.from_dict(json.loads(value))


@dataclass(frozen=True)
class AuthorizationBoundary:
    """Existing script enforcement boundary plus an optional restriction."""

    source_type: Literal["label"]
    source_id: str
    entity_ids: frozenset[str]
    allowlist: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.source_type != "label":
            raise ContractError("only label-backed script authorization is supported")
        _require_text(self.source_id, "source_id")
        if not self.entity_ids:
            raise ContractError("script authorization boundary cannot be empty")

    @property
    def effective_entities(self) -> frozenset[str]:
        if not self.allowlist:
            return self.entity_ids
        return frozenset(self.allowlist.intersection(self.entity_ids))

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_type": self.source_type,
            "source_id": self.source_id,
            "entity_ids": sorted(self.entity_ids),
            "allowlist": sorted(self.allowlist),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuthorizationBoundary:
        return cls(
            source_type=data["source_type"],
            source_id=data["source_id"],
            entity_ids=frozenset(data["entity_ids"]),
            allowlist=frozenset(data.get("allowlist", [])),
        )


@dataclass(frozen=True)
class AuthorizationCheck:
    """Result of compatibility option 2 from the approved addendum."""

    compatible: bool
    reason: str
    effective_entities: frozenset[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "compatible": self.compatible,
            "reason": self.reason,
            "effective_entities": sorted(self.effective_entities),
        }


@dataclass(frozen=True)
class ScriptCall:
    """A recorded service call that the harness never performs."""

    domain: str
    service: str
    target: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScriptCall:
        return cls(
            domain=data["domain"],
            service=data["service"],
            target=data.get("target", {}),
            data=data.get("data", {}),
        )


@dataclass(frozen=True)
class ScriptResponse:
    """Synthetic response from one of the four existing lighting scripts."""

    status: str
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in SCRIPT_STATUSES:
            raise ContractError(f"unsupported script status: {self.status!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScriptResponse:
        return cls(status=data["status"], message=data.get("message", ""), data=data.get("data", {}))


@dataclass(frozen=True)
class RouteCandidate:
    """Deterministic match claimed by a capability handler."""

    handler_id: str
    action: Literal["apply", "discover", "followup"]
    slots: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0


@dataclass(frozen=True)
class Resolution:
    """Handler result after target and effect resolution."""

    status: Literal["ok", "clarify", "refuse", "pass"]
    reason: str = ""
    target: TargetContext | None = None
    effect_key: str | None = None
    options: tuple[Choice, ...] = ()
    prompt_text: str | None = None
    script: str | None = None
    script_calls: tuple[ScriptCall, ...] = ()
    # Stage 4P: bounded classification of a dynamically resolved selector. The
    # values are TargetMember-like mappings supplied by the portable catalog.
    members: tuple[dict[str, Any], ...] = ()
    target_kind: str | None = None
    target_selector: str | None = None
    context_source: str | None = None
    clear_context: bool = False
    # Stage 4Q: provenance of an accepted value. Model output never changes
    # authorization; it only records whether the value was exact or inferred.
    match_type: str = "deterministic"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "target": self.target.to_dict() if self.target else None,
            "effect_key": self.effect_key,
            "options": [choice.to_dict() for choice in self.options],
            "prompt_text": self.prompt_text,
            "script": self.script,
            "script_calls": [call.to_dict() for call in self.script_calls],
            "members": [dict(item) for item in self.members],
            "target_kind": self.target_kind,
            "target_selector": self.target_selector,
            "context_source": self.context_source,
            "clear_context": self.clear_context,
            "match_type": self.match_type,
        }


@dataclass(frozen=True)
class OllamaRequest:
    """Tool-free structured classification request."""

    model: str
    system: str
    user: str
    format_schema: dict[str, Any]
    options: dict[str, Any] = field(default_factory=dict)
    keep_alive: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OllamaRequest:
        return cls(
            model=data["model"],
            system=data["system"],
            user=data["user"],
            format_schema=data["format_schema"],
            options=data.get("options", {}),
            keep_alive=data.get("keep_alive"),
        )


@dataclass(frozen=True)
class OllamaResponse:
    """Validated structured classification response."""

    route: str
    confidence: float
    schema_version: int = 1
    target_text: str | None = None
    effect_text: str | None = None
    choice_index: int | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ContractError(f"unsupported Ollama schema: {self.schema_version}")
        if self.route not in ALLOWED_ROUTES:
            raise ContractError(f"unsupported Ollama route: {self.route!r}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ContractError("confidence must be between 0 and 1")
        if self.choice_index is not None and self.choice_index < 1:
            raise ContractError("choice_index must be >= 1")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OllamaResponse:
        return cls(
            route=data["route"],
            confidence=float(data["confidence"]),
            schema_version=int(data.get("schema_version", 1)),
            target_text=data.get("target_text"),
            effect_text=data.get("effect_text"),
            choice_index=data.get("choice_index"),
            reason=data.get("reason", ""),
        )


@dataclass(frozen=True)
class TelemetrySpan:
    """A synthetic timing span; no production latency is measured here."""

    name: str
    started_ns: int
    ended_ns: int

    @property
    def duration_ms(self) -> float:
        return round((self.ended_ns - self.started_ns) / 1_000_000, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "started_ns": self.started_ns,
            "ended_ns": self.ended_ns,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class RouteTelemetry:
    """Bounded routing telemetry for one harness turn."""

    spans: tuple[TelemetrySpan, ...] = ()
    events: tuple[str, ...] = ()

    @property
    def total_ms(self) -> float:
        for span in self.spans:
            if span.name == "route_total":
                return span.duration_ms
        return round(sum(span.duration_ms for span in self.spans), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "spans": [span.to_dict() for span in self.spans],
            "events": list(self.events),
            "total_ms": self.total_ms,
        }


@dataclass(frozen=True)
class RouteDecision:
    """Observable result of one harness turn."""

    route: str
    speech: str
    continue_conversation: bool = False
    script_calls: tuple[ScriptCall, ...] = ()
    ollama_requested: bool = False
    session_key: tuple[str, ...] | None = None
    notes: tuple[str, ...] = ()
    execution_owner: Literal["none", "native", "custom"] = "none"
    telemetry: RouteTelemetry = field(default_factory=RouteTelemetry)
    invocation: str = "pipeline"
    agent_owned_continuation: bool = False
    # Stage 4Q inference evidence. A proposal is advisory only; these fields
    # make prompt size and provider latency measurable without conflating them
    # with deterministic routing and execution.
    semantic_requested: bool = False
    semantic_proposal: dict[str, Any] | None = None
    semantic_error: str | None = None
    semantic_prompt_chars: int = 0
    semantic_duration_ms: float = 0.0
    inference_calls: int = 0
    # Stage 4R response steering. Wording is derived after execution from a
    # separate, deterministic policy; routing, structured rows and telemetry
    # are never rewritten to make a success quiet.
    response_mode: str = "verbose"
    response_policy_evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def light_calls(self) -> tuple[ScriptCall, ...]:
        return tuple(call for call in self.script_calls if call.domain == "light")

    def to_dict(self) -> dict[str, Any]:
        return {
            "route": self.route,
            "speech": self.speech,
            "continue_conversation": self.continue_conversation,
            "script_calls": [call.to_dict() for call in self.script_calls],
            "ollama_requested": self.ollama_requested,
            "session_key": list(self.session_key) if self.session_key else None,
            "notes": list(self.notes),
            "execution_owner": self.execution_owner,
            "telemetry": self.telemetry.to_dict(),
            "invocation": self.invocation,
            "agent_owned_continuation": self.agent_owned_continuation,
            "semantic_requested": self.semantic_requested,
            "semantic_proposal": self.semantic_proposal,
            "semantic_error": self.semantic_error,
            "semantic_prompt_chars": self.semantic_prompt_chars,
            "semantic_duration_ms": self.semantic_duration_ms,
            "inference_calls": self.inference_calls,
            "response_mode": self.response_mode,
            "response_policy_evidence": dict(self.response_policy_evidence),
        }
