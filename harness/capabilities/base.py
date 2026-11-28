"""Capability handler interface used by the offline router."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..authorization import AuthorizationCheck
from ..fake_hass import FakeHass
from ..models import (
    AuthorizationBoundary,
    Resolution,
    RouteCandidate,
    ScriptResponse,
    SessionRecord,
    TargetContext,
    TurnInput,
)


@dataclass
class HandlerContext:
    """All synthetic inputs available to a capability handler."""

    hass: FakeHass
    configured_authorization: AuthorizationBoundary
    script_enforced_authorization: AuthorizationBoundary
    known_targets: dict[str, TargetContext] = field(default_factory=dict)
    effects: tuple[str, ...] = ()
    scripts: dict[str, tuple[str, str]] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)

    def capability_facts(self) -> dict[str, Any]:
        """Return bounded, non-sensitive facts suitable for routing/prompting."""

        return {
            "targets": sorted(self.known_targets),
            "effects": list(self.effects),
            "authorization_compatible": self.authorization_check().compatible,
        }

    def authorization_check(self) -> AuthorizationCheck:
        from ..authorization import verify_authorization

        return verify_authorization(
            configured=self.configured_authorization,
            script_enforced=self.script_enforced_authorization,
        )


class CapabilityHandler(ABC):
    """Domain-independent capability plugin contract."""

    domain: str = "base"
    id: str = "base"

    async def setup(self, context: HandlerContext) -> None:
        """Optional synthetic setup hook."""

    @abstractmethod
    async def capabilities(self, context: HandlerContext) -> dict[str, Any]:
        """Return bounded capability facts."""

    @abstractmethod
    async def match(
        self, turn: TurnInput, session: SessionRecord | None, context: HandlerContext
    ) -> RouteCandidate | None:
        """Claim a turn deterministically, or return None to pass it on."""

    @abstractmethod
    async def resolve(
        self,
        candidate: RouteCandidate,
        turn: TurnInput,
        session: SessionRecord | None,
        context: HandlerContext,
    ) -> Resolution:
        """Resolve wording into bounded, non-executable data."""

    @abstractmethod
    async def validate(self, resolution: Resolution, context: HandlerContext) -> AuthorizationCheck:
        """Re-check authority immediately before execution."""

    @abstractmethod
    async def execute(self, resolution: Resolution, context: HandlerContext) -> ScriptResponse:
        """Call a recorded fake script; never call a device service."""
