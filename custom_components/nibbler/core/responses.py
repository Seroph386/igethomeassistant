"""Result-derived response construction for capability executions.

The router never invents success from a script status alone. When a script
returns structured rows, speech is built from those rows and distinguishes
accepted, unauthorized, unexposed, unavailable, unsupported, failed and
deferred outcomes. A ``partial`` status is only a success when at least one row
is independently recorded as accepted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

_STATUS_GROUPS = {
    "accepted": "accepted",
    "service_accepted": "accepted",
    "applied": "accepted",
    "ok": "accepted",
    "success": "accepted",
    "unauthorized": "unauthorized",
    "missing_label": "unauthorized",
    "unexposed": "unexposed",
    "excluded": "excluded",
    "not_exposed": "unexposed",
    "unavailable": "unavailable",
    "unsupported": "unsupported",
    "failed": "failed",
    "service_failed": "failed",
    "error": "failed",
    "deferred": "deferred",
    "skipped": "skipped",
}

_ORDER = ("unauthorized", "unexposed", "excluded", "unavailable", "unsupported", "failed", "deferred", "skipped")


@dataclass(frozen=True)
class ExecutionSummary:
    """Bounded interpretation of one structured execution response."""

    rows: tuple[Mapping[str, Any], ...]
    groups: Mapping[str, tuple[str, ...]]
    requested_effect: str | None
    resolved_effect: str | None
    target: str | None
    verified: bool | None

    @property
    def accepted(self) -> tuple[str, ...]:
        return self.groups.get("accepted", ())

    @property
    def total(self) -> int:
        return len(self.rows)

    @property
    def has_structured_rows(self) -> bool:
        return bool(self.rows)

    @property
    def succeeded(self) -> bool:
        return bool(self.rows) and bool(self.accepted)

    def speech(self) -> str:
        if not self.rows:
            return ""
        head = ""
        if self.resolved_effect:
            head = f"{self.resolved_effect} effect"
            if self.target:
                head += f" on {self.target}"
        count = f"{len(self.accepted)} of {self.total} targets accepted"
        parts = [f"{head}: {count}" if head else count]
        if self.accepted:
            parts.append("Accepted: " + ", ".join(self.accepted[:5]))
        for status in _ORDER:
            names = self.groups.get(status, ())
            if names:
                parts.append(f"{status.capitalize()}: " + ", ".join(names[:5]))
        if self.verified is False:
            parts.append("Physical state was not verified")
        return "; ".join(parts) + "."


def _result_mapping(response: Any) -> Mapping[str, Any]:
    data = getattr(response, "data", None)
    result_keys = ("results", "targets", "rows", "counts", "physical_state_verified", "verification")
    for _ in range(3):
        if not isinstance(data, Mapping):
            return {}
        if any(key in data for key in result_keys) or any(
            key in data for key in _STATUS_GROUPS
        ):
            return data
        nested = next(
            (data[key] for key in ("result", "data") if isinstance(data.get(key), Mapping)),
            None,
        )
        if nested is None:
            return {}
        data = nested
    return {}


def _rows(data: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    for key in ("results", "targets", "rows"):
        value = data.get(key)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return tuple(item for item in value if isinstance(item, Mapping))
    return ()


def _row_name(row: Mapping[str, Any]) -> str:
    for key in ("friendly_name", "name", "label", "entity_id"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "one target"


def _row_status(row: Mapping[str, Any]) -> str:
    for key in ("outcome", "status", "result"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return _STATUS_GROUPS.get(value.strip().casefold(), value.strip().casefold())
    return "reported"


def _counts(data: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    nested = data.get("counts")
    if isinstance(nested, Mapping):
        source: Mapping[str, Any] = nested
    else:
        source = {
            key: value
            for key, value in data.items()
            if key in _STATUS_GROUPS and isinstance(value, int)
        }
    rows: list[Mapping[str, Any]] = []
    for status, count in source.items():
        if not isinstance(count, int) or count <= 0:
            continue
        rows.extend({"status": status, "name": f"{status} target {index}"}
                    for index in range(1, count + 1))
    return tuple(rows)


def summarize_execution(response: Any) -> ExecutionSummary:
    """Return a fail-closed summary of a script execution response."""

    data = _result_mapping(response)
    rows = _rows(data) or _counts(data)
    if not rows:
        return ExecutionSummary((), {}, None, None, None, None)

    groups: dict[str, tuple[str, ...]] = {}
    for row in rows:
        status = _row_status(row)
        groups.setdefault(status, ())
        groups[status] = groups[status] + (_row_name(row),)

    verified_value = data.get("physical_state_verified", data.get("verification"))
    if isinstance(verified_value, bool):
        verified: bool | None = verified_value
    elif isinstance(verified_value, str):
        verified = verified_value.casefold() not in ("none", "false", "no")
    else:
        verified = None

    def text(key: str) -> str | None:
        value = data.get(key)
        return value.strip() if isinstance(value, str) and value.strip() else None

    return ExecutionSummary(
        rows=rows,
        groups={key: tuple(values) for key, values in groups.items()},
        requested_effect=text("requested_effect"),
        resolved_effect=text("resolved_effect") or text("effective_effect"),
        target=text("target"),
        verified=verified,
    )


def format_execution_speech(response: Any) -> str:
    """Return speech derived from structured script rows, if available."""

    return summarize_execution(response).speech()
