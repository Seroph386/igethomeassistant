"""Integration-owned in-memory store for validated structured outcomes.

The store is the production bridge between a deterministic Stage 4J outcome and
a later conversation turn. It is keyed by conversation, origin, originating
equipment and authenticated caller, deduplicates event IDs, expires records,
and never grants authority by itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from .const import (
    FIELD_ACCEPTED_EFFECT,
    FIELD_CONVERSATION_ID,
    FIELD_KIND,
    FIELD_OPTIONS,
    FIELD_ORIGIN_ID,
    FIELD_ORIGIN_KIND,
    FIELD_OUTCOME_ID,
    FIELD_PROMPT_TEXT,
    FIELD_REASON,
    FIELD_TARGET,
)
from .core.contracts import validate_handoff_payload
from .core.models import HandoffEnvelope, TurnInput


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _expired_stamp(value: Any, now: datetime) -> bool:
    """Return whether a stored expiry stamp is at or before ``now``."""

    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc) <= now


def _origin_key(kind: str, origin_id: str | None) -> str:
    if kind == "anonymous":
        return "anonymous"
    if not origin_id:
        raise ValueError("a named origin requires an origin id")
    return f"{kind}:{origin_id}"


def _envelope_from_payload(payload: Mapping[str, Any], ttl_seconds: int) -> HandoffEnvelope:
    kind = str(payload.get(FIELD_KIND, "")).strip()
    origin_kind = str(payload.get(FIELD_ORIGIN_KIND, "")).strip()
    origin_id_value = payload.get(FIELD_ORIGIN_ID)
    origin_id = str(origin_id_value).strip() if origin_id_value is not None else None

    if origin_kind not in ("satellite", "user", "device", "anonymous"):
        raise ValueError("unsupported origin kind")
    if origin_kind == "anonymous":
        origin_id = None
    elif not origin_id:
        raise ValueError("named origin requires an origin id")

    reason = str(payload.get(FIELD_REASON, "") or "").strip()
    if kind == "refusal" and not reason:
        raise ValueError("refusal outcome requires a reason")

    now = datetime.now(timezone.utc)
    # A named user origin is an authenticated caller. Satellite/device origins
    # identify only the hardware that produced the outcome; they never attest a
    # speaker or a caller.
    equipment_key = "-"
    caller_key = "-"
    if origin_kind == "user" and origin_id:
        caller_key = f"user:{origin_id}"
    elif origin_kind in ("satellite", "device") and origin_id:
        equipment_key = f"{origin_kind}:{origin_id}"

    data: dict[str, Any] = {
        "schema_version": 1,
        "kind": kind,
        "event_id": str(payload.get(FIELD_OUTCOME_ID, "")).strip(),
        "conversation_id": str(payload.get(FIELD_CONVERSATION_ID, "")).strip(),
        "origin_key": _origin_key(origin_kind, origin_id),
        "equipment_key": equipment_key,
        "caller_key": caller_key,
        "prompt_text": str(payload.get(FIELD_PROMPT_TEXT, "")).strip(),
        "created_at": _stamp(now),
        "expires_at": _stamp(now + timedelta(seconds=ttl_seconds)),
        "reason": reason,
    }
    for field_name in (FIELD_TARGET, FIELD_ACCEPTED_EFFECT):
        if field_name in payload and payload[field_name] is not None:
            data[field_name] = dict(payload[field_name])
    if FIELD_OPTIONS in payload and payload[FIELD_OPTIONS] is not None:
        data[FIELD_OPTIONS] = [dict(item) for item in payload[FIELD_OPTIONS]]
    return validate_handoff_payload(data)


class OutcomeStore:
    """Bounded, single-use structured outcome records for one config entry."""

    def __init__(self, ttl_seconds: int = 60, *, capacity: int = 256) -> None:
        if not 1 <= ttl_seconds <= 300:
            raise ValueError("session TTL must be 1..300 seconds")
        self.ttl_seconds = ttl_seconds
        if not 1 <= capacity <= 4096:
            raise ValueError("invalid outcome capacity")
        self.capacity = capacity
        self._records: dict[tuple[str, str, str, str], HandoffEnvelope] = {}
        self._acknowledged: dict[str, dict[str, Any]] = {}
        self._delivered: dict[str, str] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _turn_key(turn: TurnInput) -> tuple[str, str, str, str]:
        return turn.session_key

    async def record(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Validate, store and acknowledge one deterministic outcome."""

        envelope = _envelope_from_payload(payload, self.ttl_seconds)
        key = (
            envelope.conversation_id,
            envelope.origin_key,
            envelope.equipment_key,
            envelope.caller_key,
        )
        async with self._lock:
            self._prune_locked()
            if envelope.event_id in self._delivered or envelope.event_id in self._acknowledged:
                previous = self._acknowledged.get(envelope.event_id)
                expires_at = (
                    previous.get("expires_at")
                    if previous
                    else self._delivered.get(envelope.event_id)
                )
                return {
                    "status": "duplicate",
                    "accepted": False,
                    "validated": True,
                    "event_id": envelope.event_id,
                    "expires_at": expires_at,
                }
            current = self._records.get(key)
            if current is not None and current.event_id == envelope.event_id:
                return {
                    "status": "duplicate",
                    "accepted": False,
                    "validated": True,
                    "event_id": envelope.event_id,
                    "expires_at": current.expires_at,
                }
            if len(self._acknowledged) >= self.capacity:
                # Reject new records rather than evict unexpired replay protection.
                raise ValueError("outcome capacity reached")
            self._records[key] = envelope
            acknowledgement = {
                "status": "accepted",
                "accepted": True,
                "validated": True,
                "event_id": envelope.event_id,
                "expires_at": envelope.expires_at,
            }
            self._acknowledged[envelope.event_id] = acknowledgement
            return dict(acknowledgement)

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        """Return the matching pending outcome once for this exact caller."""

        key = self._turn_key(turn)
        async with self._lock:
            envelope = self._records.get(key)
            if envelope is None:
                return None
            if envelope.event_id in self._delivered or not envelope.matches(turn):
                return None
            if envelope.is_expired():
                self._records.pop(key, None)
                return None
            return envelope

    async def clear(self, turn: TurnInput) -> None:
        """Mark the outcome delivered and remove it from the pending slot."""

        key = self._turn_key(turn)
        async with self._lock:
            envelope = self._records.get(key)
            if envelope is not None:
                self._delivered[envelope.event_id] = envelope.expires_at
                self._records.pop(key, None)

    async def snapshot(self) -> tuple[HandoffEnvelope, ...]:
        async with self._lock:
            self._prune_locked()
            return tuple(self._records.values())

    def _prune_locked(self) -> None:
        now = datetime.now(timezone.utc)
        expired = [key for key, envelope in self._records.items() if envelope.is_expired()]
        for key in expired:
            self._records.pop(key, None)
        for event_id, acknowledgement in list(self._acknowledged.items()):
            if _expired_stamp(acknowledgement.get("expires_at"), now):
                self._acknowledged.pop(event_id, None)
        for event_id, expires_at in list(self._delivered.items()):
            if _expired_stamp(expires_at, now):
                self._delivered.pop(event_id, None)
