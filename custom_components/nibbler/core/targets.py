"""Portable, household-agnostic target resolution for lighting capabilities.

A target is never authority. This module turns a typed or contextual selector
into a bounded candidate set using only facts supplied by the host adapter:

* explicit ``light:``, ``group:`` and ``area:`` selectors;
* live entity names, group membership and area membership;
* independent authorization facts;
* Assist exposure, availability and live capability facts.

Groups and areas are selectors, not authorized physical lights. Every physical
member is classified separately. Unexposed members are omitted from implicit
area discovery, while an explicitly named unexposed member is reported as
``unexposed`` rather than mislabelled as unauthorized.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any, Literal

from .models import TargetContext, TurnInput

Status = Literal["ok", "clarify", "refuse"]
Kind = Literal["light", "group", "area"]
Source = Literal["explicit", "satellite", "configured", "handoff", "stage4j"]
MemberStatus = Literal[
    "eligible", "unexposed", "excluded", "unauthorized", "unavailable", "unsupported"
]

EntityFactsProvider = Callable[[str], Mapping[str, Any] | None]
EntityIdsProvider = Callable[[], Sequence[str]]
AreaEntitiesProvider = Callable[[str], Sequence[str]]
AreaNameProvider = Callable[[str], str | None]
SatelliteAreaProvider = Callable[[TurnInput], str | None]


@dataclass(frozen=True)
class EntityFacts:
    """Bounded live facts for one entity, supplied by the host adapter."""

    entity_id: str
    friendly_name: str = ""
    exposed: bool = True
    available: bool = True
    effect_list: tuple[str, ...] = ()
    members: tuple[str, ...] = ()
    area_id: str | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any] | None) -> EntityFacts | None:
        """Normalize a provider mapping without trusting extra fields."""

        if value is None or not isinstance(value, Mapping):
            return None
        entity_id = str(value.get("entity_id") or "").strip()
        if not entity_id:
            return None
        effects = value.get("effect_list") or ()
        members = value.get("members") or ()
        if not isinstance(effects, (list, tuple)) or not isinstance(members, (list, tuple)):
            return None
        area = value.get("area_id")
        return cls(
            entity_id=entity_id,
            friendly_name=str(value.get("friendly_name") or "").strip(),
            exposed=bool(value.get("exposed", True)),
            available=bool(value.get("available", True)),
            effect_list=tuple(str(item) for item in effects if str(item).strip()),
            members=tuple(str(item).strip() for item in members if str(item).strip()),
            area_id=str(area).strip() if area else None,
        )


@dataclass(frozen=True)
class TargetMember:
    """One physical member and the reason it is or is not eligible."""

    entity_id: str
    status: MemberStatus
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"entity_id": self.entity_id, "status": self.status, "reason": self.reason}


@dataclass(frozen=True)
class TargetSelection:
    """A resolved selector plus independently classified physical members."""

    status: Status
    kind: Kind
    selector: str
    friendly_name: str
    source: Source
    original_text: str
    members: tuple[TargetMember, ...] = ()
    reason: str = ""

    @property
    def eligible(self) -> tuple[str, ...]:
        return tuple(m.entity_id for m in self.members if m.status == "eligible")

    @property
    def canonical(self) -> str:
        """The stable selector form understood by the configured resolver."""

        if self.kind == "light":
            return self.selector
        return f"{self.kind}:{self.selector}"

    def to_context(self) -> TargetContext:
        """Project the selection into the existing bounded target contract."""

        return TargetContext(
            entity_id=self.canonical,
            friendly_name=self.friendly_name or self.selector,
            source=self.source,
            original_text=self.original_text or self.selector,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "kind": self.kind,
            "selector": self.selector,
            "canonical": self.canonical,
            "friendly_name": self.friendly_name,
            "source": self.source,
            "original_text": self.original_text,
            "members": [member.to_dict() for member in self.members],
            "reason": self.reason,
        }


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", " ", str(text).lower()).strip()


def _name_keys(value: str, entity_id: str) -> tuple[str, ...]:
    keys = {_normalized(value), _normalized(entity_id), _normalized(entity_id.split(".", 1)[-1])}
    keys.add(_normalized(entity_id.split(".", 1)[-1].replace("_", " ")))
    return tuple(key for key in keys if key)


class TargetCatalog:
    """Resolve selectors from adapter facts without household-specific rules."""

    def __init__(
        self,
        *,
        known_targets: Mapping[str, TargetContext],
        authorized: frozenset[str],
        discovery_authorized: frozenset[str],
        entity_facts: EntityFactsProvider | None = None,
        entity_ids: EntityIdsProvider | None = None,
        area_entities: AreaEntitiesProvider | None = None,
        area_name: AreaNameProvider | None = None,
        satellite_area: SatelliteAreaProvider | None = None,
    ) -> None:
        self.known_targets = dict(known_targets)
        self.authorized = frozenset(authorized)
        self.discovery_authorized = frozenset(discovery_authorized)
        self.entity_facts = entity_facts
        self.entity_ids = entity_ids
        self.area_entities = area_entities
        self.area_name = area_name
        self.satellite_area = satellite_area

    def facts(self, entity_id: str) -> EntityFacts | None:
        """Return adapter facts, falling back to a configured target only."""

        if self.entity_facts is not None:
            normalized = EntityFacts.from_mapping(self.entity_facts(entity_id))
            if normalized is not None:
                return normalized
        for target in self.known_targets.values():
            if target.entity_id == entity_id:
                return EntityFacts(
                    entity_id=entity_id,
                    friendly_name=target.friendly_name,
                    exposed=True,
                    available=True,
                )
        return None

    def _candidates(self) -> dict[str, set[tuple[Kind, str]]]:
        """Build name keys from current live facts, never from aliases."""

        candidates: dict[str, set[tuple[Kind, str]]] = {}

        def add(key: str, candidate: tuple[Kind, str]) -> None:
            if key:
                candidates.setdefault(key, set()).add(candidate)

        for label, target in self.known_targets.items():
            add(_normalized(label), ("light", target.entity_id))
            for key in _name_keys(label, target.entity_id):
                add(key, ("light", target.entity_id))

        discoverable = set(self.authorized) | set(self.discovery_authorized)
        if self.entity_ids is not None:
            try:
                discoverable.update(
                    entity_id for entity_id in self.entity_ids()
                    if isinstance(entity_id, str) and entity_id.strip()
                )
            except (LookupError, TypeError, ValueError, OSError):
                pass
        for entity_id in sorted(discoverable):
            facts = self.facts(entity_id)
            if facts is None or not entity_id.startswith("light."):
                continue
            # Area names remain explicit selectors even when every light in the
            # area is unexposed; implicit discovery still filters the members.
            if facts.area_id:
                self._add_area_keys(facts.area_id, add)
            if facts.members:
                for key in _name_keys(facts.friendly_name or entity_id, entity_id):
                    add(key, ("group", entity_id))
                continue
            if not facts.exposed:
                # Unexposed lights are discoverable by an explicit name or ID
                # only; implicit area discovery excludes them separately.
                for key in _name_keys(facts.friendly_name or entity_id, entity_id):
                    add(key, ("light", entity_id))
                continue
            for key in _name_keys(facts.friendly_name or entity_id, entity_id):
                add(key, ("light", entity_id))

        return candidates

    def _add_area_keys(
        self, area_id: str, add: Callable[[str, tuple[Kind, str]], None]
    ) -> None:
        add(_normalized(area_id), ("area", area_id))
        name = self.area_name(area_id) if self.area_name else None
        if name:
            name_key = _normalized(name)
            add(name_key, ("area", area_id))
            add(f"{name_key} lights", ("area", area_id))
            add(f"all {name_key} lights", ("area", area_id))

    def _typed_selector(self, text: str) -> tuple[Kind, str] | None:
        lowered = text.strip().lower()
        for prefix, kind in (("group:", "group"), ("area:", "area"), ("light:", "light")):
            if lowered.startswith(prefix):
                selector = lowered[len(prefix) :].strip()
                if selector:
                    return kind, selector
        return None

    def _candidate_for(self, kind: Kind, selector: str) -> tuple[Kind, str] | None:
        matches = self._candidates().get(_normalized(selector), set())
        typed = {item for item in matches if item[0] == kind}
        if len(typed) == 1:
            return next(iter(typed))
        return None

    def _refuse(self, kind: Kind, selector: str, source: Source, original: str,
                reason: str) -> TargetSelection:
        return TargetSelection("refuse", kind, selector, "", source, original, reason=reason)

    def _ambiguous(self, original: str = "") -> TargetSelection:
        return TargetSelection(
            status="clarify", kind="light", selector="", friendly_name="",
            source="explicit", original_text=original, reason="ambiguous_target",
        )

    def resolve(
        self,
        *,
        turn: TurnInput,
        text: str | None,
        action: str,
        source: Source,
        implicit_area: bool = True,
    ) -> TargetSelection:
        """Resolve one explicit or contextual selector."""

        allowed = self.discovery_authorized if action == "discover" else self.authorized
        original = text or ""

        typed = self._typed_selector(original) if original else None
        if typed is not None:
            kind, selector = typed
            if kind == "light":
                if selector.startswith("light."):
                    return self._light(selector, source, original, allowed)
                found = self._candidate_for("light", selector)
                return (self._light(found[1], source, original, allowed) if found
                        else self._refuse(kind, selector, source, original, "target_not_found"))
            if kind == "group":
                facts = self.facts(selector)
                if facts is not None and facts.members:
                    return self._group(selector, source, original, allowed)
                found = self._candidate_for("group", selector)
                return (self._group(found[1], source, original, allowed) if found
                        else self._refuse(kind, selector, source, original, "target_not_found"))
            facts = self.facts(selector)
            if facts is not None and facts.area_id:
                selector = facts.area_id
            else:
                found = self._candidate_for("area", selector)
                if found is None:
                    return self._refuse(kind, selector, source, original, "target_not_found")
                selector = found[1]
            return self._area(selector, source, original, allowed, implicit=False)

        if original:
            key = _normalized(original)
            matches = self._candidates().get(key, set())
            if len(matches) > 1:
                return self._ambiguous(original)
            if len(matches) == 1:
                kind, selector = next(iter(matches))
                if kind == "light":
                    return self._light(selector, source, original, allowed)
                if kind == "group":
                    return self._group(selector, source, original, allowed)
                return self._area(selector, source, original, allowed, implicit=False)
            if original.startswith("light."):
                return self._light(original.lower(), source, original, allowed)
            return self._refuse("light", "", source, original, "target_not_recognized")

        if implicit_area and self.satellite_area is not None:
            area_id = self.satellite_area(turn)
            if area_id:
                return self._area(area_id, "satellite", "here", allowed, implicit=True)

        return TargetSelection("clarify", "light", "", "", source, "",
                               reason="target_missing")

    def _light(
        self,
        entity_id: str,
        source: Source,
        original: str,
        allowed: frozenset[str],
    ) -> TargetSelection:
        facts = self.facts(entity_id)
        if facts is None:
            return self._refuse("light", entity_id, source, original, "target_not_found")
        if entity_id not in allowed:
            member = TargetMember(entity_id, "unauthorized", "target is outside script authorization")
        elif not facts.exposed:
            member = TargetMember(entity_id, "unexposed", "target is not exposed to conversation")
        elif not facts.available:
            member = TargetMember(entity_id, "unavailable", "target is unavailable")
        else:
            member = TargetMember(entity_id, "eligible")
        status: Status = "ok" if member.status == "eligible" else "refuse"
        return TargetSelection(
            status, "light", entity_id, facts.friendly_name, source, original,
            (member,), "" if status == "ok" else member.reason,
        )

    def _physical_members(
        self,
        entity_id: str,
        allowed: frozenset[str],
        *,
        implicit: bool,
        seen: frozenset[str] = frozenset(),
    ) -> tuple[TargetMember | EntityFacts, ...]:
        """Expand a group to classified physical light members."""

        if entity_id in seen:
            return ()
        facts = self.facts(entity_id)
        if facts is None or not facts.members:
            return ()
        result: list[TargetMember | EntityFacts] = []
        for member_id in facts.members:
            if not member_id.startswith("light."):
                continue
            member = self.facts(member_id)
            if member is None or member.members:
                result.extend(
                    self._physical_members(member_id, allowed, implicit=implicit,
                                           seen=seen | {entity_id})
                )
                continue
            if implicit and not member.exposed:
                result.append(TargetMember(
                    member_id, "excluded",
                    "not exposed to conversation; omitted from implicit discovery",
                ))
                continue
            if member_id not in allowed:
                result.append(TargetMember(member_id, "unauthorized",
                                           "member is outside script authorization"))
            elif not member.exposed:
                result.append(TargetMember(member_id, "unexposed",
                                           "member is not exposed to conversation"))
            elif not member.available:
                result.append(TargetMember(member_id, "unavailable", "member is unavailable"))
            else:
                result.append(member)
        return result

    def _area_members(
        self, area_id: str, allowed: frozenset[str], *, implicit: bool
    ) -> tuple[TargetMember | EntityFacts, ...]:
        if self.area_entities is None:
            return ()
        result: list[TargetMember | EntityFacts] = []
        seen: set[str] = set()
        for entity_id in self.area_entities(area_id) or ():
            if not entity_id.startswith("light.") or entity_id in seen:
                continue
            seen.add(entity_id)
            facts = self.facts(entity_id)
            if facts is None:
                continue
            if facts.members:
                result.extend(self._physical_members(entity_id, allowed, implicit=implicit))
                continue
            if implicit and not facts.exposed:
                result.append(TargetMember(
                    entity_id, "excluded",
                    "not exposed to conversation; omitted from implicit discovery",
                ))
                continue
            if entity_id not in allowed:
                result.append(TargetMember(entity_id, "unauthorized",
                                           "member is outside script authorization"))
            elif not facts.exposed:
                result.append(TargetMember(entity_id, "unexposed",
                                           "member is not exposed to conversation"))
            elif not facts.available:
                result.append(TargetMember(entity_id, "unavailable", "member is unavailable"))
            else:
                result.append(facts)
        return result

    def _selector_result(
        self,
        *,
        kind: Kind,
        selector: str,
        source: Source,
        original: str,
        members: Sequence[TargetMember | EntityFacts],
        implicit: bool,
    ) -> TargetSelection:
        name = self.area_name(selector) if kind == "area" and self.area_name else None
        if not name:
            facts = self.facts(selector)
            name = facts.friendly_name if facts else selector
        eligible = tuple(item for item in members if isinstance(item, EntityFacts))
        distinct: dict[str, EntityFacts] = {item.entity_id: item for item in eligible}
        classified: dict[str, TargetMember] = {}
        for item in members:
            if isinstance(item, TargetMember):
                classified.setdefault(item.entity_id, item)
        for entity_id in sorted(distinct):
            classified[entity_id] = TargetMember(entity_id, "eligible")
        if not distinct:
            statuses = {item.status for item in classified.values()}
            reason = (
                "no exposed authorized targets"
                if implicit and ("excluded" in statuses or "unauthorized" in statuses)
                else "no eligible physical targets"
            )
            return TargetSelection("refuse", kind, selector, name or "", source, original,
                                   tuple(classified.values()), reason)
        return TargetSelection("ok", kind, selector, name or "", source, original,
                               tuple(classified.values()))

    def _group(
        self, entity_id: str, source: Source, original: str, allowed: frozenset[str]
    ) -> TargetSelection:
        facts = self.facts(entity_id)
        if facts is None or not facts.members:
            return self._refuse("group", entity_id, source, original, "target_not_found")
        members = self._physical_members(entity_id, allowed, implicit=False)
        return self._selector_result(kind="group", selector=entity_id, source=source,
                                     original=original, members=members, implicit=False)

    def _area(
        self, area_id: str, source: Source, original: str, allowed: frozenset[str], *, implicit: bool
    ) -> TargetSelection:
        members = self._area_members(area_id, allowed, implicit=implicit)
        return self._selector_result(kind="area", selector=area_id, source=source,
                                     original=original, members=members, implicit=implicit)

    @staticmethod
    def apply_effect_support(
        selection: TargetSelection,
        entity_facts: EntityFactsProvider | None,
        effect: str,
    ) -> TargetSelection:
        """Mark eligible members whose live capability list lacks ``effect``."""

        if entity_facts is None or selection.status != "ok":
            return selection
        wanted = _normalized(effect)
        unsupported: set[str] = set()
        for member in selection.members:
            if member.status != "eligible":
                continue
            facts = EntityFacts.from_mapping(entity_facts(member.entity_id))
            if facts is None:
                continue
            live = {_normalized(item) for item in facts.effect_list}
            if wanted not in live:
                unsupported.add(member.entity_id)
        if not unsupported:
            return selection
        members = tuple(
            TargetMember(item.entity_id, "unsupported", "member lacks the requested capability")
            if item.entity_id in unsupported else item
            for item in selection.members
        )
        if not any(item.status == "eligible" for item in members):
            return TargetSelection("refuse", selection.kind, selection.selector,
                                   selection.friendly_name, selection.source,
                                   selection.original_text, members,
                                   "effect unsupported on discovered targets")
        return TargetSelection("ok", selection.kind, selection.selector,
                               selection.friendly_name, selection.source,
                               selection.original_text, members)
