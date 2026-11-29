"""Portable, deterministic response steering.

Response wording is a separate concern from semantic inference, authorization,
routing and execution. The policy consumes an already-completed decision; it
never selects a target, calls a service, changes a session or asks a model.
Its only output is whether spoken confirmation is suppressed or shortened.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .responses import ExecutionSummary, summarize_execution

RESPONSE_MODES = ("verbose", "silent_same_area_observable_success")
SUCCESS_ACTIONS = ("apply", "followup")
_MISSING = object()


@dataclass(frozen=True)
class ResponsePolicyConfig:
    """A future config-entry/profile setting for spoken acknowledgement style."""

    mode: Literal["verbose", "silent_same_area_observable_success"] = "verbose"
    concise_success: str = "Done."

    def __post_init__(self) -> None:
        if self.mode not in RESPONSE_MODES:
            raise ValueError(f"unsupported response mode: {self.mode!r}")
        if not self.concise_success.strip():
            raise ValueError("concise_success must not be empty")

    @classmethod
    def from_dict(cls, data: Any = None) -> ResponsePolicyConfig:
        if data is None:
            return cls()
        if isinstance(data, str):
            return cls(mode=data)  # type: ignore[arg-type]
        if not isinstance(data, Mapping):
            raise ValueError("response_policy must be a mapping or mode name")
        return cls(
            mode=data.get("mode", "verbose"),  # type: ignore[arg-type]
            concise_success=str(data.get("concise_success", "Done.")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "concise_success": self.concise_success}


@dataclass(frozen=True)
class ResponsePolicyContext:
    """Read-only facts used to decide whether success is locally observable."""

    satellite_area_provider: Callable[[Any], str | None] | None = None
    entity_facts_provider: Callable[[str], Any] | None = None
    area_entities_provider: Callable[[str], Any] | None = None

    def area_for(
        self, entity_id: str, facts: Mapping[str, Any], *, candidate_area: str | None = None
    ) -> str | None:
        explicit = facts.get("area_id")
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()
        if candidate_area and self.area_entities_provider is not None:
            members = _iter_ids(self.area_entities_provider(candidate_area))
            if entity_id in members:
                return candidate_area
        return None

    def observable_for(self, entity_id: str, facts: Mapping[str, Any]) -> bool:
        explicit = facts.get("observable", _MISSING)
        if explicit is not _MISSING:
            return explicit is True
        # An effect-capable target with an accepted service call is observable
        # in the originating room. A target with no known capability is not.
        return bool(facts.get("effect_list"))

    def sensitive_for(self, entity_id: str, facts: Mapping[str, Any]) -> bool:
        return facts.get("sensitive") is True


def _iter_ids(value: Any) -> tuple[str, ...]:
    if isinstance(value, Mapping):
        keys = tuple(value.keys())
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        keys = tuple(value)
    else:
        return ()
    return tuple(item for item in keys if isinstance(item, str))


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _accepted_rows(response: Any) -> tuple[Mapping[str, Any], ...]:
    data = _mapping(getattr(response, "data", None))
    for key in ("results", "targets", "rows"):
        value = data.get(key)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return tuple(row for row in value if isinstance(row, Mapping))
    return ()


def _row_accepted(row: Mapping[str, Any]) -> bool:
    for key in ("outcome", "status", "result"):
        value = row.get(key)
        if isinstance(value, str):
            return value.strip().casefold() in (
                "accepted", "applied", "ok", "service_accepted", "success"
            )
    return False


def _row_entity_id(row: Mapping[str, Any]) -> str | None:
    value = row.get("entity_id")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _facts_for(
    entity_id: str,
    context: ResponsePolicyContext,
    known_targets: Mapping[str, Any],
) -> Mapping[str, Any]:
    if context.entity_facts_provider is not None:
        facts = _mapping(context.entity_facts_provider(entity_id))
        if facts:
            return facts
    for target in known_targets.values():
        if getattr(target, "entity_id", None) == entity_id:
            return {}
    return {}


def evaluate_response_policy(
    *,
    config: ResponsePolicyConfig,
    context: ResponsePolicyContext,
    turn: Any,
    action: str,
    response: Any,
    decision: Any,
    known_targets: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Return ``(response_mode, evidence)`` without mutating the decision."""

    evidence: dict[str, Any] = {
        "mode": config.mode,
        "eligible": False,
        "reason": "policy_disabled",
    }
    if config.mode != "silent_same_area_observable_success":
        return "verbose", evidence

    evidence["reason"] = "ineligible_decision"
    if action not in SUCCESS_ACTIONS or decision.execution_owner != "custom":
        return "verbose", evidence
    if response.status != "ok":
        return "verbose", evidence
    summary: ExecutionSummary = summarize_execution(response)
    if not summary.succeeded or not summary.has_structured_rows:
        return "verbose", evidence

    rows = _accepted_rows(response)
    if not rows or not all(_row_accepted(row) for row in rows):
        evidence["reason"] = "not_all_rows_accepted"
        return "verbose", evidence

    satellite_area = (
        context.satellite_area_provider(turn)
        if context.satellite_area_provider is not None
        else None
    )
    evidence["satellite_area"] = satellite_area
    if not satellite_area:
        evidence["reason"] = "unknown_satellite_area"
        return "concise_success", evidence

    targets = known_targets or {}
    accepted_ids: list[str] = []
    for row in rows:
        entity_id = _row_entity_id(row)
        if not entity_id:
            evidence["reason"] = "unresolved_accepted_target"
            return "concise_success", evidence
        accepted_ids.append(entity_id)
    evidence["accepted_targets"] = tuple(accepted_ids)

    outside: list[str] = []
    non_observable: list[str] = []
    sensitive: list[str] = []
    unknown_area: list[str] = []
    for entity_id in accepted_ids:
        facts = _facts_for(entity_id, context, targets)
        if context.sensitive_for(entity_id, facts):
            sensitive.append(entity_id)
        area = context.area_for(entity_id, facts, candidate_area=satellite_area)
        if not area:
            unknown_area.append(entity_id)
        elif area != satellite_area:
            outside.append(entity_id)
        if not context.observable_for(entity_id, facts):
            non_observable.append(entity_id)

    evidence.update(
        {
            "outside_area": tuple(outside),
            "unknown_area": tuple(unknown_area),
            "non_observable": tuple(non_observable),
            "sensitive": tuple(sensitive),
        }
    )
    if sensitive or non_observable:
        evidence["reason"] = "not_quietable"
        return "verbose", evidence
    if outside or unknown_area:
        evidence["reason"] = "outside_or_unknown_area"
        return "concise_success", evidence

    evidence["eligible"] = True
    evidence["reason"] = "quiet_success"
    return "silent_same_area_observable_success", evidence
