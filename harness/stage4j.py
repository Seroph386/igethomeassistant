"""Simulated Stage 4J outcome handoff producer.

This module models what a deterministic sentence-trigger automation could
publish after a service has accepted a target, effect, or clarification. It is
a pure in-memory simulation: no Home Assistant script is called and no event
leaves the harness.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import count
from typing import Any

from .handoff import HandoffTransport
from .models import (
    Choice,
    EffectContext,
    HandoffEnvelope,
    TargetContext,
    TurnInput,
)


def _stamp(offset_seconds: int) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


class Stage4JOutcomeSimulator:
    """Emit structured outcome envelopes for replay tests."""

    def __init__(self, transport: HandoffTransport, ttl_seconds: int = 60) -> None:
        if ttl_seconds <= 0 or ttl_seconds > 300:
            raise ValueError("handoff TTL must be 1..300 seconds")
        self.transport = transport
        self.ttl_seconds = ttl_seconds
        self._counter = count(1)

    def _envelope(
        self,
        *,
        kind: str,
        turn: TurnInput,
        prompt_text: str,
        event_id: str | None,
        target: TargetContext | None = None,
        accepted_effect: EffectContext | None = None,
        options: tuple[Choice, ...] = (),
        reason: str = "",
    ) -> HandoffEnvelope:
        return HandoffEnvelope(
            kind=kind,  # type: ignore[arg-type]
            conversation_id=turn.conversation_id,
            origin_key=turn.origin.key,
            equipment_key=turn.equipment_key,
            caller_key=turn.caller_key,
            prompt_text=prompt_text,
            event_id=event_id or f"stage4j-{next(self._counter):04d}",
            target=target,
            accepted_effect=accepted_effect,
            options=options,
            reason=reason,
            created_at=_stamp(-1),
            expires_at=_stamp(self.ttl_seconds),
        )

    def command_envelope(
        self,
        turn: TurnInput,
        target: TargetContext,
        effect_key: str,
        *,
        requested_text: str | None = None,
        match_type: str = "stage4j_script",
        event_id: str | None = None,
    ) -> HandoffEnvelope:
        effect = EffectContext(
            requested_text=requested_text or turn.text,
            resolved_effect=effect_key,
            match_type=match_type,
        )
        return self._envelope(
            kind="command",
            turn=turn,
            prompt_text="Command accepted.",
            event_id=event_id,
            target=target,
            accepted_effect=effect,
        )

    def clarification_envelope(
        self,
        turn: TurnInput,
        target: TargetContext,
        options: list[dict[str, Any]] | tuple[Choice, ...],
        *,
        prompt_text: str,
        event_id: str | None = None,
    ) -> HandoffEnvelope:
        choices = tuple(
            item if isinstance(item, Choice) else Choice.from_dict(item)
            for item in options
        )
        return self._envelope(
            kind="clarification",
            turn=turn,
            prompt_text=prompt_text,
            event_id=event_id,
            target=target,
            options=choices,
        )

    def refusal_envelope(
        self,
        turn: TurnInput,
        reason: str,
        *,
        event_id: str | None = None,
    ) -> HandoffEnvelope:
        return self._envelope(
            kind="refusal",
            turn=turn,
            prompt_text="Command refused.",
            event_id=event_id,
            reason=reason,
        )

    async def emit_command(
        self,
        turn: TurnInput,
        target: TargetContext,
        effect_key: str,
        **kwargs: Any,
    ) -> HandoffEnvelope:
        envelope = self.command_envelope(turn, target, effect_key, **kwargs)
        await self.transport.write(envelope)
        return envelope

    async def emit_clarification(
        self,
        turn: TurnInput,
        target: TargetContext,
        options: list[dict[str, Any]] | tuple[Choice, ...],
        *,
        prompt_text: str,
        event_id: str | None = None,
    ) -> HandoffEnvelope:
        envelope = self.clarification_envelope(
            turn,
            target,
            options,
            prompt_text=prompt_text,
            event_id=event_id,
        )
        await self.transport.write(envelope)
        return envelope

    async def emit_refusal(
        self,
        turn: TurnInput,
        reason: str,
        *,
        event_id: str | None = None,
    ) -> HandoffEnvelope:
        envelope = self.refusal_envelope(turn, reason, event_id=event_id)
        await self.transport.write(envelope)
        return envelope
