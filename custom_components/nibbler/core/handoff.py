"""Structured context handoff transports for the offline investigation.

These transports model ways a deterministic Stage 4J-style automation could
pass structured context to a future Nibbler conversation entity. None of them
is installed or connected to Home Assistant in this stage.

The event transport models same-cycle delivery only: Home Assistant's event bus
has no replay for a later conversational turn. The helper-state transport models
a short-lived, caller-bound, single-use state record that can be read by a later
turn. Both are evaluated in the tests and design notes.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any, Protocol, runtime_checkable

from .contracts import validate_handoff_payload
from .models import HandoffEnvelope, TurnInput

_MARKER_RE = re.compile(r"\[\[nibbler-context:([A-Za-z0-9_-]+)\]\]")


@runtime_checkable
class HandoffTransport(Protocol):
    async def write(self, envelope: HandoffEnvelope) -> None: ...

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None: ...

    async def clear(self, turn: TurnInput) -> None: ...


def _b64encode(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def _b64decode(value: str) -> str:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding).decode("utf-8")


class MemoryHandoffTransport:
    """Internal reference transport for integration-to-integration handoff."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str, str], str] = {}
        self._delivered: set[str] = set()

    @staticmethod
    def _key(turn: TurnInput) -> tuple[str, str, str, str]:
        return turn.session_key

    async def write(self, envelope: HandoffEnvelope) -> None:
        key = (
            envelope.conversation_id,
            envelope.origin_key,
            envelope.equipment_key,
            envelope.caller_key,
        )
        self._records[key] = envelope.to_json()

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        raw = self._records.get(self._key(turn))
        if raw is None:
            return None
        envelope = validate_handoff_payload(json.loads(raw))
        if envelope.event_id in self._delivered:
            return None
        return envelope if envelope.matches(turn) else None

    async def clear(self, turn: TurnInput) -> None:
        key = self._key(turn)
        raw = self._records.pop(key, None)
        if raw is not None:
            try:
                envelope = validate_handoff_payload(json.loads(raw))
            except ValueError:
                return
            self._delivered.add(envelope.event_id)


class HelperStateHandoffTransport:
    """Model a helper entity used as a keyed, single-use handoff bus.

    In a future production implementation this would require a separately
    approved automation change. The harness only reads and writes FakeHass
    states, so it cannot affect a live installation.
    """

    consumed_attribute = "nibbler_consumed_events"

    def __init__(self, hass: Any, helper_entity_id: str) -> None:
        if not helper_entity_id.startswith("input_text."):
            raise ValueError("helper handoff entity must be an input_text helper")
        self.hass = hass
        self.helper_entity_id = helper_entity_id
        self.attribute = "nibbler_handoff_json"

    def _consumed(self) -> list[str]:
        state = self.hass.states.get(self.helper_entity_id)
        if state is None:
            return []
        value = state.attributes.get(self.consumed_attribute, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def write(self, envelope: HandoffEnvelope) -> None:
        attributes = {self.consumed_attribute: self._consumed()}
        attributes[self.attribute] = envelope.to_json()
        self.hass.states.set(self.helper_entity_id, "ready", attributes)

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        state = self.hass.states.get(self.helper_entity_id)
        if state is None or state.state != "ready":
            return None
        raw = state.attributes.get(self.attribute)
        if not isinstance(raw, str):
            return None
        envelope = validate_handoff_payload(json.loads(raw))
        if envelope.event_id in self._consumed():
            return None
        return envelope if envelope.matches(turn) else None

    async def clear(self, turn: TurnInput) -> None:
        state = self.hass.states.get(self.helper_entity_id)
        if state is None:
            return
        raw = state.attributes.get(self.attribute)
        consumed = self._consumed()
        if isinstance(raw, str):
            try:
                envelope = validate_handoff_payload(json.loads(raw))
            except ValueError:
                envelope = None
            if envelope is not None and envelope.event_id not in consumed:
                consumed.append(envelope.event_id)
        attributes = dict(state.attributes)
        attributes.pop(self.attribute, None)
        attributes[self.consumed_attribute] = consumed
        self.hass.states.set(self.helper_entity_id, "idle", attributes)


class ChatLogMarkerTransport:
    """Model recovery of context from a marker embedded in assistant text.

    This proves round-trip feasibility but is not recommended: the marker is
    visible in user-facing speech and depends on a private text convention. The
    production router never parses assistant text for handoff state.
    """

    @staticmethod
    def encode(envelope: HandoffEnvelope, speech: str) -> str:
        return f"{speech} [[nibbler-context:{_b64encode(envelope.to_json())}]]"

    async def write(self, envelope: HandoffEnvelope) -> None:
        raise NotImplementedError("chat-log markers are produced via encode(), not write()")

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        raise NotImplementedError("use read_from_contents(turn, contents) for chat logs")

    async def clear(self, turn: TurnInput) -> None:
        return None

    def read_from_contents(
        self, turn: TurnInput, assistant_contents: tuple[str, ...]
    ) -> HandoffEnvelope | None:
        for content in reversed(assistant_contents):
            match = _MARKER_RE.search(content)
            if match is None:
                continue
            envelope = validate_handoff_payload(json.loads(_b64decode(match.group(1))))
            return envelope if envelope.matches(turn) else None
        return None


class EventHandoffTransport:
    """Model an event-bus handoff.

    Events are useful for notifying a listener in the same instant, but they
    are not replayable. A follow-up turn cannot recover context from an event
    after the listener has returned, so ``read`` intentionally returns None.
    """

    def __init__(self, hass: Any) -> None:
        self.hass = hass
        self.event_type = "nibbler_context_handoff"

    async def write(self, envelope: HandoffEnvelope) -> None:
        await self.hass.bus.async_fire(self.event_type, envelope.to_dict())

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        return None

    async def clear(self, turn: TurnInput) -> None:
        return None


class Stage4JOutcomeEventTransport:
    """Model internal-event delivery of a Stage 4J structured outcome.

    A listener that is active when the event is fired can consume it. Events
    that arrive before a listener, or while no listener is attached, are missed;
    this class exposes ``drop_pending`` to simulate that boundary. Duplicate
    event IDs are delivered at most once.
    """

    def __init__(self, hass: Any, event_type: str = "nibbler_stage4j_outcome") -> None:
        self.hass = hass
        self.event_type = event_type
        self._pending: list[HandoffEnvelope] = []
        self._delivered: set[str] = set()

    async def write(self, envelope: HandoffEnvelope) -> None:
        await self.hass.bus.async_fire(self.event_type, envelope.to_dict())
        self._pending.append(envelope)

    async def read(self, turn: TurnInput) -> HandoffEnvelope | None:
        while self._pending:
            envelope = self._pending.pop(0)
            if envelope.event_id in self._delivered:
                continue
            self._delivered.add(envelope.event_id)
            # Return the envelope even on mismatch so the session manager can
            # record a rejected handoff. This does not grant any authority.
            return envelope
        return None

    async def clear(self, turn: TurnInput) -> None:
        return None

    def drop_pending(self) -> None:
        """Simulate a listener that was absent when the event was fired."""

        self._pending.clear()
