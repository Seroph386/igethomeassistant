"""Deterministic capability-handler registry."""

from __future__ import annotations

from .base import CapabilityHandler, HandlerContext
from ..models import RouteCandidate, SessionRecord, TurnInput


class CapabilityRegistry:
    """Ask enabled handlers in a fixed order; first claim wins."""

    def __init__(self, handlers: list[CapabilityHandler] | None = None) -> None:
        self.handlers: list[CapabilityHandler] = list(handlers or [])
        if len({handler.id for handler in self.handlers}) != len(self.handlers):
            raise ValueError("capability handler ids must be unique")

    async def setup(self, context: HandlerContext) -> None:
        for handler in self.handlers:
            await handler.setup(context)

    async def match(
        self, turn: TurnInput, session: SessionRecord | None, context: HandlerContext
    ) -> tuple[CapabilityHandler, RouteCandidate] | None:
        for handler in self.handlers:
            candidate = await handler.match(turn, session, context)
            if candidate is not None:
                return handler, candidate
        return None

    async def capabilities(self, context: HandlerContext) -> dict[str, dict]:
        return {
            handler.id: await handler.capabilities(context)
            for handler in self.handlers
        }
