"""Bounded semantic inference for portable capability handlers.

The model only proposes an interpretation. It never receives entity IDs,
service names, scripts, authorization grants or a device tool. Its output is
validated against the exact candidate values supplied by the host before any
handler can act on it. Exact supported values always take precedence over an
inferred equivalent.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
import json
import re
import time
from typing import Any, Literal, Protocol

from .models import ContractError

Intent = Literal["apply", "discover", "native", "clarify", "refuse"]
MatchType = Literal["exact", "inferred", "none"]

SEMANTIC_INTENTS: tuple[Intent, ...] = (
    "apply", "discover", "native", "clarify", "refuse"
)

SEMANTIC_FORMAT_SCHEMA: dict[str, Any] = {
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

_PROPOSAL_FIELDS = set(SEMANTIC_FORMAT_SCHEMA["properties"])
_MAX_CANDIDATES = 16
_MAX_TARGETS = 10
_MAX_LABEL_CHARS = 64
_MAX_TEXT_CHARS = 500
_MAX_REASON_CHARS = 200
_DEFAULT_MIN_CONFIDENCE = 0.7


def _normalized(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _bounded_labels(values: Sequence[Any], limit: int) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        label = str(value).strip()[:_MAX_LABEL_CHARS]
        key = _normalized(label)
        if label and key and key not in seen:
            seen.add(key)
            result.append(label)
        if len(result) >= limit:
            break
    return tuple(result)


@dataclass(frozen=True)
class InferenceRequest:
    """A compact, tool-free prompt containing only bounded candidates."""

    system: str
    user: str
    format_schema: dict[str, Any] = field(
        default_factory=lambda: dict(SEMANTIC_FORMAT_SCHEMA)
    )

    @property
    def prompt_chars(self) -> int:
        return len(self.system) + len(self.user)


@dataclass(frozen=True)
class InferenceProposal:
    """A validated interpretation that still carries no execution authority."""

    intent: Intent
    capability: str | None
    target_text: str | None
    value: str | None
    value_text: str | None
    match_type: MatchType
    confidence: float
    reason: str

    @property
    def uses_context(self) -> bool:
        return self.target_text == "here"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class InferenceResult:
    """Provider outcome bounded to one inference call."""

    request: InferenceRequest
    proposal: InferenceProposal | None = None
    error: str | None = None
    duration_ms: float = 0.0


class SemanticInferenceClient(Protocol):
    """Injectable provider contract: one prompt in, one bounded payload out."""

    async def infer(self, request: InferenceRequest) -> dict[str, Any] | None: ...


class FakeSemanticInferenceClient:
    """Scripted inference provider; no HTTP endpoint and no device access."""

    def __init__(self, responses: Sequence[dict[str, Any] | None] | None = None) -> None:
        self.responses: list[dict[str, Any] | None] = list(responses or [])
        self.requests: list[InferenceRequest] = []

    async def infer(self, request: InferenceRequest) -> dict[str, Any] | None:
        self.requests.append(request)
        if not self.responses:
            return None
        return self.responses.pop(0)

    def recorded(self) -> tuple[InferenceRequest, ...]:
        return tuple(self.requests)


def build_semantic_request(
    *,
    text: str,
    capabilities: Mapping[str, Sequence[str]],
    targets: Sequence[str],
    room_name: str | None = None,
) -> InferenceRequest:
    """Build a focused prompt from user-facing names and exact candidate values."""

    compact_capabilities = {
        str(name)[:_MAX_LABEL_CHARS]: list(_bounded_labels(values, _MAX_CANDIDATES))
        for name, values in list(capabilities.items())[:_MAX_CANDIDATES]
    }
    target_labels = list(_bounded_labels(targets, _MAX_TARGETS))
    system = (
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
    user = json.dumps(
        {
            "text": str(text)[:_MAX_TEXT_CHARS],
            "room_context": str(room_name)[:_MAX_LABEL_CHARS] if room_name else None,
            "capabilities": compact_capabilities,
            "targets": target_labels,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return InferenceRequest(system=system, user=user)


def validate_proposal_payload(
    payload: Any,
    *,
    capabilities: Mapping[str, Sequence[str]],
    targets: Sequence[str],
) -> InferenceProposal:
    """Validate a proposal against the exact candidates supplied to the model."""

    if not isinstance(payload, dict):
        raise ContractError("semantic proposal must be a JSON object")
    unknown = set(payload) - _PROPOSAL_FIELDS
    if unknown:
        raise ContractError(f"semantic proposal has unknown fields: {sorted(unknown)}")
    missing = set(SEMANTIC_FORMAT_SCHEMA["required"]) - set(payload)
    if missing:
        raise ContractError(f"semantic proposal missing fields: {sorted(missing)}")
    if payload.get("schema_version") != 1:
        raise ContractError("unsupported semantic proposal schema_version")

    intent = payload.get("intent")
    if intent not in SEMANTIC_INTENTS:
        raise ContractError(f"semantic intent is not allowed: {intent!r}")

    capability = payload.get("capability")
    if capability is not None:
        if not isinstance(capability, str):
            raise ContractError("semantic capability must be a string or null")
        capability_keys = {_normalized(key): str(key) for key in capabilities}
        canonical_capability = capability_keys.get(_normalized(capability))
        if canonical_capability is None:
            raise ContractError("semantic capability was not supplied as a candidate")
        capability = canonical_capability
    if intent in ("apply", "discover") and capability is None:
        raise ContractError("actionable semantic proposal requires a capability")

    target_text = payload.get("target_text")
    if target_text is not None:
        if not isinstance(target_text, str):
            raise ContractError("semantic target_text must be a string or null")
        target = target_text.strip()
        if target.casefold() == "here":
            target_text = "here"
        else:
            target_keys = {_normalized(item): str(item) for item in targets}
            canonical_target = target_keys.get(_normalized(target))
            if canonical_target is None:
                raise ContractError("semantic target was not supplied as a candidate")
            target_text = canonical_target

    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise ContractError("semantic confidence must be a number")
    confidence = float(confidence)
    if not 0.0 <= confidence <= 1.0:
        raise ContractError("semantic confidence must be between 0 and 1")

    reason = payload.get("reason")
    if not isinstance(reason, str) or len(reason) > _MAX_REASON_CHARS:
        raise ContractError("semantic reason must be a short string")

    value_text = payload.get("value_text")
    value_key = payload.get("value_key")
    for name, value in (("value_text", value_text), ("value_key", value_key)):
        if value is not None and (not isinstance(value, str) or len(value) > _MAX_REASON_CHARS):
            raise ContractError(f"semantic {name} must be a short string or null")

    value: str | None = None
    match_type: MatchType = "none"
    if intent == "apply":
        if capability is None:
            raise ContractError("semantic apply requires a capability")
        exact: dict[str, str] = {}
        for candidate in capabilities.get(capability, ()):
            exact.setdefault(_normalized(candidate), str(candidate))
        if _normalized(value_text) in exact:
            # An exact supported value in the wording always wins.
            value = exact[_normalized(value_text)]
            match_type = "exact"
        elif _normalized(value_key) in exact:
            value = exact[_normalized(value_key)]
            match_type = "inferred"
        else:
            raise ContractError("semantic value is not an exact capability candidate")
    elif intent == "discover" and value_key is not None:
        raise ContractError("discovery proposal must not select a value")

    return InferenceProposal(
        intent=intent,
        capability=capability,
        target_text=target_text,
        value=value,
        value_text=value_text,
        match_type=match_type,
        confidence=confidence,
        reason=reason.strip(),
    )


class SemanticInferenceEngine:
    """Run one bounded inference call and validate its proposal."""

    def __init__(
        self,
        client: SemanticInferenceClient,
        *,
        min_confidence: float = _DEFAULT_MIN_CONFIDENCE,
    ) -> None:
        self.client = client
        self.min_confidence = float(min_confidence)

    async def propose(
        self,
        *,
        text: str,
        capabilities: Mapping[str, Sequence[str]],
        targets: Sequence[str],
        room_name: str | None = None,
    ) -> InferenceResult:
        request = build_semantic_request(
            text=text, capabilities=capabilities, targets=targets, room_name=room_name
        )
        started = time.perf_counter()
        payload = await self.client.infer(request)
        duration_ms = (time.perf_counter() - started) * 1000.0
        if payload is None:
            return InferenceResult(
                request=request, error="inference_unavailable", duration_ms=duration_ms
            )
        try:
            proposal = validate_proposal_payload(
                payload, capabilities=capabilities, targets=targets
            )
        except ContractError as exc:
            return InferenceResult(
                request=request, error=f"invalid_proposal: {exc}", duration_ms=duration_ms
            )
        if (
            proposal.intent in ("apply", "discover")
            and proposal.confidence < self.min_confidence
        ):
            return InferenceResult(
                request=request, error="low_confidence", duration_ms=duration_ms
            )
        return InferenceResult(
            request=request, proposal=proposal, duration_ms=duration_ms
        )
