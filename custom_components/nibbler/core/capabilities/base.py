"""Capability handler interface used by the offline router."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..authorization import AuthorizationCheck
from .metadata import EffectMetadataStore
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
    """All inputs available to a capability handler.

    ``hass`` is any adapter exposing ``services.async_call``. The harness uses
    FakeHass; the integration uses a gateway that blocks device calls.
    """

    hass: Any
    configured_authorization: AuthorizationBoundary
    script_enforced_authorization: AuthorizationBoundary | None
    known_targets: dict[str, TargetContext] = field(default_factory=dict)
    effects: tuple[str, ...] = ()
    scripts: dict[str, tuple[str, str]] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    effect_metadata: EffectMetadataStore | None = None
    device_model: str | None = None
    live_effects: tuple[str, ...] | None = None
    live_effect_provider: Callable[[str], tuple[str, ...] | None] | None = None
    model_provider: Callable[[str], str | None] | None = None
    policy_provider: Callable[[], AuthorizationBoundary | None] | None = None
    label_provider: Callable[[str], frozenset[str] | None] | None = None
    # Stage 4P host facts. They are advisory inputs to target resolution; the
    # host adapter owns exposure, registry and live state access.
    entity_facts_provider: Callable[[str], Mapping[str, Any] | None] | None = None
    entity_ids_provider: Callable[[], Sequence[str]] | None = None
    area_entities_provider: Callable[[str], Sequence[str]] | None = None
    area_name_provider: Callable[[str], str | None] | None = None
    satellite_area_provider: Callable[[TurnInput], str | None] | None = None

    def execution_authorization(self) -> AuthorizationCheck:
        """Require fresh enforcement facts independent of UI settings."""
        from ..authorization import verify_authorization

        declared = self.authorization_check()
        if not declared.compatible:
            return declared
        try:
            policy = self.policy_provider() if self.policy_provider else None
            members = self.label_provider(policy.source_id) if policy and self.label_provider else None
        except (LookupError, ValueError, OSError):
            policy, members = None, None
        if not policy or members is None or policy.entity_ids != members:
            return AuthorizationCheck(False, "live policy or label membership unverified", frozenset())
        current = verify_authorization(configured=self.configured_authorization, script_enforced=policy)
        if not current.compatible:
            return current
        return AuthorizationCheck(True, current.reason, current.effective_entities & declared.effective_entities)

    def model_for(self, entity_id: str) -> str | None:
        if self.model_provider:
            return self.model_provider(entity_id)
        # Legacy single-target fixture model; never borrow it for another light.
        ids = {target.entity_id for target in self.known_targets.values()}
        return self.device_model if ids == {entity_id} else None

    def capability_facts(self) -> dict[str, Any]:
        """Return bounded, non-sensitive facts suitable for routing/prompting."""

        metadata = (
            self.effect_metadata.summary(
                device_model=self.device_model,
                live_effects=self.effects if self.live_effects is None else self.live_effects,
            )
            if self.effect_metadata is not None
            else {"available": False, "verification_counts": {}, "entries": 0}
        )
        return {
            "targets": sorted(self.known_targets),
            "effects": list(self.effects),
            "effect_metadata": metadata,
            "authorization_compatible": self.authorization_check().compatible,
        }

    def semantic_facts(
        self, capability_id: str, *, area_id: str | None = None
    ) -> dict[str, Any]:
        """Return focused names and exact values for a semantic prompt.

        Only user-facing names are returned. Entity IDs, service names and
        authorization sources never enter the inference prompt. Unexposed
        targets are excluded, and an optional area narrows live capability
        candidates to that room's exposed lights.
        """

        candidates: list[str] = []
        seen: set[str] = set()

        def add(value: Any) -> None:
            label = str(value or "").strip()
            key = label.casefold()
            if label and key not in seen:
                seen.add(key)
                candidates.append(label)

        def facts_for(entity_id: str | None) -> Mapping[str, Any] | None:
            if not entity_id or self.entity_facts_provider is None:
                return None
            try:
                value = self.entity_facts_provider(entity_id)
            except (LookupError, TypeError, ValueError, OSError):
                return None
            return value if isinstance(value, Mapping) else None

        def add_target(label: Any, entity_id: str | None = None) -> None:
            facts = facts_for(entity_id)
            if facts is None:
                add(label)
                return
            if not facts.get("exposed", True):
                return
            fact_area = facts.get("area_id")
            if area_id and fact_area and str(fact_area) != area_id:
                return
            add(label)

        for label, target in self.known_targets.items():
            add_target(label, target.entity_id)
            add_target(target.friendly_name, target.entity_id)

        if area_id and self.area_name_provider is not None:
            try:
                add(self.area_name_provider(area_id))
            except (LookupError, TypeError, ValueError, OSError):
                pass

        effects: list[str] = []
        effect_seen: set[str] = set()

        def add_effects(values: Any) -> None:
            if not isinstance(values, (list, tuple)):
                return
            for effect in values:
                label = str(effect).strip()
                key = label.casefold()
                if label and key not in effect_seen:
                    effect_seen.add(key)
                    effects.append(label)

        try:
            entity_ids = tuple(self.entity_ids_provider()) if self.entity_ids_provider else ()
        except (LookupError, TypeError, ValueError, OSError):
            entity_ids = ()
        for entity_id in entity_ids:
            facts = facts_for(str(entity_id))
            if facts is None or not facts.get("exposed", True):
                continue
            fact_area = facts.get("area_id")
            if area_id and fact_area and str(fact_area) != area_id:
                continue
            add(facts.get("friendly_name"))
            add_effects(facts.get("effect_list"))
            if fact_area and self.area_name_provider is not None:
                try:
                    add(self.area_name_provider(str(fact_area)))
                except (LookupError, TypeError, ValueError, OSError):
                    pass
        if not effects:
            add_effects(
                self.live_effects if self.live_effects is not None else self.effects
            )
        return {
            "capabilities": {capability_id: tuple(effects[:16])},
            "targets": tuple(candidates[:10]),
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
