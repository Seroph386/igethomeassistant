"""Short-lived, caller-isolated session state for the offline harness."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .models import (
    Choice,
    EffectContext,
    HandoffEnvelope,
    SessionRecord,
    TargetContext,
    TurnInput,
)


class SessionStore:
    """In-memory session store keyed by conversation ID plus origin key."""

    def __init__(self, ttl_seconds: int = 60) -> None:
        if ttl_seconds <= 0 or ttl_seconds > 300:
            raise ValueError("session TTL must be 1..300 seconds")
        self.ttl_seconds = ttl_seconds
        self._sessions: dict[tuple[str, str], SessionRecord] = {}
        self._lock = asyncio.Lock()

    async def get(
        self, turn: TurnInput, *, now: datetime | None = None
    ) -> SessionRecord | None:
        key = (turn.conversation_id, turn.origin.key)
        async with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            if session.is_expired(now):
                self._sessions.pop(key, None)
                return None
            return session

    async def get_or_create(self, turn: TurnInput) -> SessionRecord:
        key = (turn.conversation_id, turn.origin.key)
        current = await self.get(turn)
        if current is not None:
            return current
        async with self._lock:
            current = self._sessions.get(key)
            if current is not None and not current.is_expired():
                return current
            now = datetime.now(timezone.utc)
            stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
            expires = now + timedelta(seconds=self.ttl_seconds)
            expires_stamp = expires.isoformat(timespec="seconds").replace("+00:00", "Z")
            session = SessionRecord(
                conversation_id=turn.conversation_id,
                origin_key=turn.origin.key,
                created_at=stamp,
                expires_at=expires_stamp,
            )
            self._sessions[key] = session
            return session

    async def has_processed(self, turn: TurnInput, event_id: str) -> bool:
        session = await self.get(turn)
        return session is not None and event_id in session.processed_events

    async def apply_handoff(
        self, turn: TurnInput, envelope: HandoffEnvelope
    ) -> SessionRecord | None:
        """Seed a session only when the envelope matches this exact caller.

        The envelope is advisory context, never authority. Command handoffs
        record the target and effect already accepted by a script. Clarification
        handoffs record ordered, single-use choices. Refusal handoffs remove all
        actionable context.
        """

        if not envelope.matches(turn):
            return None
        session = await self.get_or_create(turn)
        async with self._lock:
            if envelope.event_id in session.processed_events:
                return None
            session.processed_events = (*session.processed_events[-19:], envelope.event_id)
            session.last_event_id = envelope.event_id

            if envelope.kind == "refusal":
                session.invalidate(envelope.reason)
            elif envelope.kind == "command":
                session.last_target = envelope.target
                session.last_effect = envelope.accepted_effect
                session.consume_choice()
                session.refusal_memory = None
            else:
                session.last_target = envelope.target
                session.last_effect = None
                session.pending_choices = envelope.options
                session.awaiting_followup = bool(envelope.options)
                session.single_use_token = uuid4().hex if envelope.options else None
                session.refusal_memory = None

            session.touch(self.ttl_seconds)
            session.last_route = f"handoff_{envelope.kind}"
        return session

    async def set_pending(
        self, session: SessionRecord, choices: tuple[Choice, ...]
    ) -> str:
        token = uuid4().hex
        async with self._lock:
            session.pending_choices = choices
            session.awaiting_followup = bool(choices)
            session.single_use_token = token if choices else None
            session.touch(self.ttl_seconds)
        return token

    async def record_apply(
        self,
        session: SessionRecord,
        *,
        target: TargetContext,
        effect: EffectContext,
        route: str,
    ) -> None:
        async with self._lock:
            session.last_target = target
            session.last_effect = effect
            session.refusal_memory = None
            session.touch(self.ttl_seconds)
            session.consume_choice()
            session.last_route = route

    async def record_refusal(self, session: SessionRecord, reason: str) -> None:
        async with self._lock:
            session.invalidate(reason)
            session.touch(self.ttl_seconds)
            session.last_route = "refuse"

    async def seed(self, session: SessionRecord) -> None:
        """Insert a synthetic session record for fixture replay only."""

        async with self._lock:
            self._sessions[session.key] = session

    async def clear(self, turn: TurnInput) -> None:
        key = (turn.conversation_id, turn.origin.key)
        async with self._lock:
            self._sessions.pop(key, None)

    async def prune(self, *, now: datetime | None = None) -> int:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        async with self._lock:
            expired = [key for key, value in self._sessions.items() if value.is_expired(current)]
            for key in expired:
                self._sessions.pop(key, None)
            return len(expired)

    async def snapshot(self) -> tuple[SessionRecord, ...]:
        async with self._lock:
            return tuple(self._sessions.values())
