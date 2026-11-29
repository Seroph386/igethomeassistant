"""Bounded semantic inference for portable capability handlers.

The model returns only bounded candidate indices. It never receives entity IDs,
service names, scripts, authorization grants or a device tool. The host resolves
every index against the exact candidate catalog it supplied, derives the match
type from the original wording, and validates authorization separately before
any handler can act. Exact supported values take precedence over inferred ones.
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
CandidateDecision = Literal["equivalent", "no_match", "ambiguous"]

SEMANTIC_INTENTS: tuple[Intent, ...] = (
    "apply",
    "discover",
    "native",
    "clarify",
    "refuse",
)
SEMANTIC_SCHEMA_VERSION = 2
CANDIDATE_DECISIONS: tuple[CandidateDecision, ...] = (
    "equivalent",
    "no_match",
    "ambiguous",
)
_CANDIDATE_FIELDS = frozenset({"decision", "candidate"})

_BASE_SEMANTIC_FORMAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "intent",
        "capability",
        "target",
        "value",
        "confidence",
    ],
    "properties": {
        "schema_version": {"const": SEMANTIC_SCHEMA_VERSION},
        "intent": {"enum": list(SEMANTIC_INTENTS)},
        "capability": {"type": ["integer", "null"], "minimum": 0, "maximum": 0},
        "target": {"type": ["integer", "null"], "minimum": 0, "maximum": 0},
        "value": {"type": ["integer", "null"], "minimum": 0, "maximum": 0},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

_PROPOSAL_FIELDS = set(_BASE_SEMANTIC_FORMAT_SCHEMA["properties"])
_MAX_CANDIDATES = 16
_MAX_TARGETS = 10
_MAX_LABEL_CHARS = 64
_MAX_TEXT_CHARS = 500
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


def build_semantic_format_schema(
    *,
    capability_count: int,
    value_count: int,
    target_count: int,
) -> dict[str, Any]:
    """Constrain the contract to the exact candidate counts for this request."""

    schema = json.loads(json.dumps(_BASE_SEMANTIC_FORMAT_SCHEMA))
    schema["properties"]["capability"]["maximum"] = max(int(capability_count) - 1, 0)
    schema["properties"]["target"]["maximum"] = max(int(target_count), 0)
    schema["properties"]["value"]["maximum"] = max(int(value_count) - 1, 0)
    return schema


@dataclass(frozen=True)
class InferenceRequest:
    """A compact, tool-free prompt containing only bounded candidate indices."""

    system: str
    user: str
    format_schema: dict[str, Any] = field(
        default_factory=lambda: json.loads(json.dumps(_BASE_SEMANTIC_FORMAT_SCHEMA))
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


@dataclass(frozen=True)
class CandidateProposal:
    """A two-field decision after the host established all other routing facts."""

    decision: CandidateDecision
    value: str | None
    match_type: MatchType

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CandidateResult:
    """Provider outcome for the minimal candidate-selection contract."""

    request: InferenceRequest
    proposal: CandidateProposal | None = None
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
    """Build a focused prompt from user-facing names and exact candidate indices."""

    compact_capabilities = [
        {
            "index": index,
            "id": str(name)[:_MAX_LABEL_CHARS],
            "values": list(_bounded_labels(values, _MAX_CANDIDATES)),
        }
        for index, (name, values) in enumerate(
            list(capabilities.items())[:_MAX_CANDIDATES]
        )
    ]
    target_labels = list(_bounded_labels(targets, _MAX_TARGETS))
    target_catalog = [{"index": 0, "label": "here"}] + [
        {"index": index, "label": label}
        for index, label in enumerate(target_labels, start=1)
    ]
    max_values = max((len(item["values"]) for item in compact_capabilities), default=0)
    system = (
        "Choose exactly one intent from "
        + ", ".join(SEMANTIC_INTENTS)
        + ". Return only the declared JSON schema. Use integer indices, never "
        "names, free text or explanations. capability is an index from the "
        "capabilities list, or null. target 0 means the stated room context; "
        "target 1 or greater is an index from the targets list; null means no "
        "target. value is an index into the selected capability's values and "
        "is allowed only for apply; use null otherwise. If the wording names a "
        "listed value or target exactly, choose its index. A loose resemblance "
        "is not enough: if no listed value is an exact or clear equivalent, "
        "choose clarify. Color words, brightness changes, unrelated commands "
        "such as music, and explicit refusals must use native or refuse and "
        "must not select a capability or value. This proposal never grants "
        "execution authority."
    )
    user = json.dumps(
        {
            "text": str(text)[:_MAX_TEXT_CHARS],
            "room_context": str(room_name)[:_MAX_LABEL_CHARS] if room_name else None,
            "capabilities": compact_capabilities,
            "targets": target_catalog,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return InferenceRequest(
        system=system,
        user=user,
        format_schema=build_semantic_format_schema(
            capability_count=len(compact_capabilities),
            value_count=max_values,
            target_count=len(target_labels),
        ),
    )


def build_candidate_request(*, text: str, values: Sequence[Any]) -> InferenceRequest:
    """Ask only for the remaining value uncertainty, not the whole route.

    The host has already established the action, target and capability. The
    prompt contains only bounded value labels and the original wording, with
    no household identifiers or execution authority.
    """

    labels = list(_bounded_labels(values, _MAX_CANDIDATES))
    system = (
        "The action, target and capability are already established. Decide only "
        "the remaining value request. Return exactly the declared two-field JSON "
        "object: decision and candidate. Use decision 'equivalent' with a candidate "
        "index only when one listed value is a clear, supported equivalent of the "
        "request. Use 'no_match' when no listed value is supported or equivalent. "
        "Use 'ambiguous' when more than one listed value is plausible. A loose "
        "resemblance is not enough. Never add action, target, capability, "
        "confidence, explanation or any other field."
    )
    user = json.dumps(
        {
            "text": str(text)[:_MAX_TEXT_CHARS],
            "values": labels,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    format_schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["decision", "candidate"],
        "properties": {
            "decision": {"enum": list(CANDIDATE_DECISIONS)},
            "candidate": {
                "type": ["integer", "null"],
                "minimum": 0,
                "maximum": max(len(labels) - 1, 0),
            },
        },
    }
    return InferenceRequest(system=system, user=user, format_schema=format_schema)


def _index_value(payload: Any, field_name: str) -> int | None:
    value = payload.get(field_name)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ContractError(f"semantic {field_name} must be an integer index or null")
    if value < 0:
        raise ContractError(f"semantic {field_name} index must not be negative")
    return value


def _exact_candidate(values: Sequence[str], text: str) -> str | None:
    normalized_text = _normalized(text)
    if not normalized_text:
        return None
    matches = [
        str(value)
        for value in values
        if _normalized(value) and _normalized(value) in normalized_text
    ]
    if not matches:
        return None
    return sorted(matches, key=lambda value: len(_normalized(value)), reverse=True)[0]


def validate_proposal_payload(
    payload: Any,
    *,
    capabilities: Mapping[str, Sequence[str]],
    targets: Sequence[str],
    text: str,
) -> InferenceProposal:
    """Resolve bounded indices against the exact host-supplied candidate catalog."""

    if not isinstance(payload, dict):
        raise ContractError("semantic proposal must be a JSON object")
    unknown = set(payload) - _PROPOSAL_FIELDS
    if unknown:
        raise ContractError(f"semantic proposal has unknown fields: {sorted(unknown)}")
    missing = set(_BASE_SEMANTIC_FORMAT_SCHEMA["required"]) - set(payload)
    if missing:
        raise ContractError(f"semantic proposal missing fields: {sorted(missing)}")
    if payload.get("schema_version") != SEMANTIC_SCHEMA_VERSION:
        raise ContractError("unsupported semantic proposal schema_version")

    intent = payload.get("intent")
    if intent not in SEMANTIC_INTENTS:
        raise ContractError(f"semantic intent is not allowed: {intent!r}")

    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise ContractError("semantic confidence must be a number")
    confidence = float(confidence)
    if not 0.0 <= confidence <= 1.0:
        raise ContractError("semantic confidence must be between 0 and 1")

    capability_items = [
        (str(name), tuple(_bounded_labels(values, _MAX_CANDIDATES)))
        for name, values in list(capabilities.items())[:_MAX_CANDIDATES]
    ]
    target_labels = tuple(_bounded_labels(targets, _MAX_TARGETS))
    capability_index = _index_value(payload, "capability")
    target_index = _index_value(payload, "target")
    value_index = _index_value(payload, "value")

    capability: str | None = None
    if capability_index is not None:
        if capability_index >= len(capability_items):
            raise ContractError("semantic capability index was not supplied as a candidate")
        capability = capability_items[capability_index][0]

    target_text: str | None = None
    if target_index is not None:
        if target_index == 0:
            target_text = "here"
        elif target_index <= len(target_labels):
            target_text = target_labels[target_index - 1]
        else:
            raise ContractError("semantic target index was not supplied as a candidate")

    if intent in ("native", "clarify", "refuse"):
        if capability is not None or value_index is not None:
            raise ContractError(f"semantic {intent} must not select capability or value")
        return InferenceProposal(
            intent=intent,
            capability=None,
            target_text=target_text,
            value=None,
            value_text=None,
            match_type="none",
            confidence=confidence,
            reason="semantic_refusal" if intent == "refuse" else "semantic_proposal",
        )

    if capability is None:
        raise ContractError("actionable semantic proposal requires a capability")

    values = capability_items[
        next(index for index, item in enumerate(capability_items) if item[0] == capability)
    ][1]
    if intent == "discover":
        if value_index is not None:
            raise ContractError("discovery proposal must not select a value")
        return InferenceProposal(
            intent=intent,
            capability=capability,
            target_text=target_text,
            value=None,
            value_text=None,
            match_type="none",
            confidence=confidence,
            reason="semantic_proposal",
        )

    if value_index is None or value_index >= len(values):
        raise ContractError("semantic value index was not supplied as a candidate")
    value = values[value_index]
    exact = _exact_candidate(values, text)
    match_type: MatchType = "exact" if exact == value else "inferred"
    return InferenceProposal(
        intent=intent,
        capability=capability,
        target_text=target_text,
        value=value,
        value_text=value if match_type == "exact" else None,
        match_type=match_type,
        confidence=confidence,
        reason="semantic_proposal",
    )


def validate_candidate_payload(
    payload: Any,
    *,
    values: Sequence[Any],
    text: str,
) -> CandidateProposal:
    """Validate the two-field decision against the exact supplied value list."""

    if not isinstance(payload, dict):
        raise ContractError("candidate decision must be a JSON object")
    unknown = set(payload) - _CANDIDATE_FIELDS
    if unknown:
        raise ContractError(f"candidate decision has unknown fields: {sorted(unknown)}")
    missing = _CANDIDATE_FIELDS - set(payload)
    if missing:
        raise ContractError(f"candidate decision missing fields: {sorted(missing)}")

    decision = payload.get("decision")
    if decision not in CANDIDATE_DECISIONS:
        raise ContractError(f"candidate decision is not allowed: {decision!r}")
    candidate = _index_value(payload, "candidate")

    if decision != "equivalent":
        if candidate is not None:
            raise ContractError(f"candidate decision {decision} must not select a value")
        return CandidateProposal(decision=decision, value=None, match_type="none")

    if candidate is None:
        raise ContractError("equivalent candidate decision requires an index")
    labels = tuple(_bounded_labels(values, _MAX_CANDIDATES))
    if candidate >= len(labels):
        raise ContractError("candidate index was not supplied as a candidate")
    value = labels[candidate]
    exact = _exact_candidate(labels, text)
    match_type: MatchType = "exact" if exact == value else "inferred"
    return CandidateProposal(decision=decision, value=value, match_type=match_type)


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
                payload,
                capabilities=capabilities,
                targets=targets,
                text=text,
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

    async def propose_candidate(
        self,
        *,
        text: str,
        values: Sequence[Any],
    ) -> CandidateResult:
        """Resolve only a remaining value uncertainty with one inference call."""

        request = build_candidate_request(text=text, values=values)
        started = time.perf_counter()
        payload = await self.client.infer(request)
        duration_ms = (time.perf_counter() - started) * 1000.0
        if payload is None:
            return CandidateResult(
                request=request, error="inference_unavailable", duration_ms=duration_ms
            )
        try:
            proposal = validate_candidate_payload(payload, values=values, text=text)
        except ContractError as exc:
            return CandidateResult(
                request=request,
                error=f"invalid_candidate_decision: {exc}",
                duration_ms=duration_ms,
            )
        return CandidateResult(
            request=request, proposal=proposal, duration_ms=duration_ms
        )
