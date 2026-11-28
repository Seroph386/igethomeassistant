"""Local, supplemental effect metadata for deterministic semantic filtering.

The live Home Assistant ``effect_list`` remains authoritative for which effect
names exist. Metadata in this module only adds locally sourced attributes such
as colors, palettes, themes, moods and animation characteristics. It never
creates an effect, grants authority, calls a service or contacts a network.

Metadata can be marked ``verified``, ``inferred`` or ``unknown``. A missing
entry is reported as unknown metadata, never as proof that no effects exist.

Queries are AND-only. OR queries such as "pink or blue" require both attributes
and are not supported as OR. Negative attribute queries ("no", "not",
"without", "except", "exclude", "avoid", "never") return no actionable
candidates rather than attempting an unsupported set difference. Explicit model
or entity metadata takes precedence over generic metadata for the same effect.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import re
from typing import Any, Iterable, Literal, Mapping

Verification = Literal["verified", "inferred", "unknown"]

_VERIFICATION_LEVELS: tuple[Verification, ...] = ("verified", "inferred", "unknown")
_VERIFICATION_RANK: dict[Verification, int] = {
    "verified": 3,
    "inferred": 2,
    "unknown": 1,
}


def _scope_rank(entry: "EffectMetadata") -> int:
    """Prefer entity/model metadata over a generic entry for the same effect."""

    if entry.entity_id and entry.device_model:
        return 2
    if entry.entity_id or entry.device_model:
        return 1
    return 0

_STOPWORDS = frozenset(
    {
        "a",
        "activate",
        "an",
        "and",
        "any",
        "are",
        "available",
        "can",
        "change",
        "choose",
        "color",
        "colors",
        "colour",
        "colours",
        "effect",
        "effects",
        "find",
        "for",
        "get",
        "give",
        "have",
        "has",
        "here",
        "how",
        "i",
        "in",
        "is",
        "it",
        "light",
        "lights",
        "list",
        "me",
        "of",
        "on",
        "pick",
        "please",
        "room",
        "set",
        "show",
        "switch",
        "that",
        "the",
        "them",
        "there",
        "these",
        "this",
        "to",
        "use",
        "what",
        "which",
        "with",
        "you",
        "your",
    }
)

# Generic language aliases only. No household device, entity, label or endpoint
# is encoded here.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "blue": ("blue", "azure", "cyan"),
    "bright": ("bright", "vivid", "brilliant"),
    "calm": ("calm", "relaxing", "quiet", "soothing", "gentle"),
    "colorful": ("colorful", "colourful", "multicolor", "rainbow"),
    "fast": ("fast", "quick", "rapid", "energetic"),
    "flash": ("flash", "flashing", "strobe"),
    "green": ("green", "emerald"),
    "orange": ("orange", "amber"),
    "pink": ("pink", "rose", "magenta", "blush"),
    "purple": ("purple", "violet", "lavender"),
    "red": ("red", "crimson"),
    "relax": ("relax", "relaxing", "calm", "soothing"),
    "relaxing": ("relaxing", "relax", "calm", "soothing"),
    "slow": ("slow", "gradual"),
    "storm": ("storm", "stormy", "thunder", "thunderstorm", "lightning"),
    "stormy": ("stormy", "storm", "thunderstorm", "lightning"),
    "thunder": ("thunder", "thunderstorm", "storm", "lightning"),
    "thunderstorm": ("thunderstorm", "thunder", "storm", "lightning"),
    "transition": ("transition", "transitions", "fade", "flow", "animation"),
    "transitions": ("transition", "transitions", "fade", "flow", "animation"),
    "warm": ("warm", "cozy", "amber"),
    "white": ("white", "snow"),
    "yellow": ("yellow", "gold"),
}


def _tuple(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = (value,)
    return tuple(str(item).strip() for item in items if str(item).strip())


def _tokens(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]+", str(text).lower()))


def tokenize_query(
    text: str, *, exclude_phrases: Iterable[str] = ()
) -> tuple[str, ...]:
    """Return meaningful query tokens after removing route and target words."""

    cleaned = str(text).lower()
    for phrase in exclude_phrases:
        value = str(phrase).strip().lower()
        if value:
            cleaned = re.sub(rf"\b{re.escape(value)}\b", " ", cleaned)
    tokens = re.findall(r"[a-z0-9]+", cleaned)
    return tuple(token for token in tokens if token not in _STOPWORDS)


def _aliases(token: str) -> tuple[str, ...]:
    return _SYNONYMS.get(token, (token,))


# A speed or color query needs evidence in that attribute, not an evocative
# effect name, description, or an unrelated mood. Free text remains searchable
# for terms outside the controlled vocabulary.
_ATTRIBUTE_GROUPS = (
    (("colors", "palettes"), ("blue", "green", "orange", "pink", "purple", "red", "white", "yellow", "colorful")),
    (("speed", "animation"), ("slow", "fast", "transition", "transitions", "flash")),
    (("moods",), ("calm", "relax", "relaxing")),
    (("themes", "categories"), ("storm", "stormy", "thunder", "thunderstorm")),
)


_FIELD_NAMES = {
    "color": ("colors", "palettes"), "colour": ("colors", "palettes"),
    "palette": ("palettes",), "theme": ("themes",), "category": ("categories",),
    "mood": ("moods",), "animation": ("animation",), "speed": ("speed",),
    "description": ("description",),
}


def _field_constraints(query: str) -> dict[str, tuple[str, ...]]:
    """Bind explicit attribute names, including values outside the vocabulary."""
    words = re.findall(r"[a-z0-9]+", query.lower())
    constraints = {}
    fields = None
    for i, word in enumerate(words):
        if word in _FIELD_NAMES:
            fields = _FIELD_NAMES[word]
            if i and words[i - 1] not in _STOPWORDS and (
                    i + 1 == len(words) or words[i + 1] in {"for", "in", "on", "and", "with"}):
                constraints[words[i - 1]] = fields
        elif word in {"with", "for", "in", "on"}:
            fields = None
        elif fields and word not in _STOPWORDS:
            constraints[word] = fields
    return constraints


def _attribute_match(entry: EffectMetadata, token: str, fields: tuple[str, ...] | None) -> bool:
    if fields:
        return any(set(_aliases(token)) & _tokens(v)
                   for field in fields for v in _tuple(getattr(entry, field)))
    for group_fields, words in _ATTRIBUTE_GROUPS:
        aliases = {alias for word in words if token == word or token in _aliases(word)
                   for alias in _aliases(word)}
        if aliases:
            values = (v for name in group_fields for v in _tuple(getattr(entry, name)))
            return any(aliases & _tokens(value) for value in values)
    return token in entry.attribute_tokens()


@dataclass(frozen=True)
class EffectMetadata:
    """Supplemental attributes for one live effect name.

    ``device_model`` scopes an entry to one reported device model.
    ``compatible_models`` is ``None`` for unrestricted/unknown compatibility, an
    empty tuple for explicitly incompatible, or an explicit tuple of models.
    """

    effect: str
    colors: tuple[str, ...] = ()
    palettes: tuple[str, ...] = ()
    themes: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    moods: tuple[str, ...] = ()
    animation: tuple[str, ...] = ()
    speed: str | None = None
    description: str = ""
    verification: Verification = "unknown"
    source: str = "local_cache"
    entity_id: str | None = None
    device_model: str | None = None
    compatible_models: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        effect = str(self.effect or "").strip()
        if not effect:
            raise ValueError("effect metadata requires an effect name")
        verification = str(self.verification).strip().lower()
        if verification not in _VERIFICATION_LEVELS:
            raise ValueError("verification must be verified, inferred or unknown")
        for name in ("colors", "palettes", "themes", "categories", "moods", "animation"):
            object.__setattr__(self, name, _tuple(getattr(self, name)))
        if self.compatible_models is not None:
            object.__setattr__(self, "compatible_models", _tuple(self.compatible_models))
        object.__setattr__(self, "effect", effect)
        object.__setattr__(self, "verification", verification)
        object.__setattr__(self, "description", str(self.description or "").strip())
        object.__setattr__(self, "source", str(self.source or "local_cache").strip())
        for name in ("entity_id", "device_model", "speed"):
            value = getattr(self, name)
            object.__setattr__(self, name, str(value).strip() if value else None)

    @property
    def rank(self) -> int:
        return _VERIFICATION_RANK[self.verification]

    def attribute_tokens(self) -> frozenset[str]:
        """Return searchable tokens from all supplemental attributes."""

        values: list[str] = []
        values.extend(self.colors)
        values.extend(self.palettes)
        values.extend(self.themes)
        values.extend(self.categories)
        values.extend(self.moods)
        values.extend(self.animation)
        if self.speed:
            values.append(self.speed)
        values.append(self.description)
        return frozenset(token for value in values for token in _tokens(value))

    def matches_identity(
        self, *, entity_id: str | None = None, device_model: str | None = None
    ) -> bool:
        """Return whether this entry is scoped to the supplied device identity."""

        if self.entity_id and self.entity_id.casefold() != (entity_id or "").casefold():
            return False
        if (
            self.device_model
            and self.device_model.casefold() != (device_model or "").casefold()
        ):
            return False
        return True

    def matches_scope(
        self, *, entity_id: str | None = None, device_model: str | None = None
    ) -> bool:
        """Return whether this entry applies to the supplied device context."""

        if not self.matches_identity(entity_id=entity_id, device_model=device_model):
            return False
        if self.compatible_models is not None:
            if not device_model:
                return False
            allowed = {model.casefold() for model in self.compatible_models}
            if device_model.casefold() not in allowed:
                return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect": self.effect,
            "colors": list(self.colors),
            "palettes": list(self.palettes),
            "themes": list(self.themes),
            "categories": list(self.categories),
            "moods": list(self.moods),
            "animation": list(self.animation),
            "speed": self.speed,
            "description": self.description,
            "verification": self.verification,
            "source": self.source,
            "entity_id": self.entity_id,
            "device_model": self.device_model,
            "compatible_models": (
                None if self.compatible_models is None else list(self.compatible_models)
            ),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EffectMetadata:
        compatible = value.get("compatible_models")
        return cls(
            effect=value["effect"],
            colors=value.get("colors", ()),
            palettes=value.get("palettes", ()),
            themes=value.get("themes", ()),
            categories=value.get("categories", ()),
            moods=value.get("moods", ()),
            animation=value.get("animation", ()),
            speed=value.get("speed"),
            description=value.get("description", ""),
            verification=value.get("verification", "unknown"),
            source=value.get("source", "local_cache"),
            entity_id=value.get("entity_id"),
            device_model=value.get("device_model"),
            compatible_models=None if compatible is None else _tuple(compatible),
        )


@dataclass(frozen=True)
class EffectCandidate:
    """A deterministic metadata match for one live effect name."""

    effect: str
    verification: Verification
    source: str
    score: int
    matched_tokens: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect": self.effect,
            "verification": self.verification,
            "source": self.source,
            "score": self.score,
            "matched_tokens": list(self.matched_tokens),
        }


@dataclass(frozen=True)
class MetadataFilterResult:
    """Bounded result of deterministic attribute filtering."""

    candidates: tuple[EffectCandidate, ...] = ()
    metadata_available: bool = False
    query_tokens: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "metadata_available": self.metadata_available,
            "query_tokens": list(self.query_tokens),
        }


class EffectMetadataStore:
    """In-memory local cache with overridable user corrections.

    Persistence is deliberately outside this stage. A correction is simply an
    entry that replaces the entry with the same effect/entity/model scope.
    """

    def __init__(self, entries: Iterable[EffectMetadata] = ()) -> None:
        self._entries: dict[tuple[str, str, str, str], EffectMetadata] = {}
        for entry in entries:
            self.add(entry)

    @staticmethod
    def _key(entry: EffectMetadata) -> tuple[str, str, str, str]:
        compatible = entry.compatible_models
        compatibility = (
            "*" if compatible is None else ",".join(model.casefold() for model in compatible)
        )
        return (
            entry.effect.casefold(),
            (entry.entity_id or "").casefold(),
            (entry.device_model or "").casefold(),
            compatibility,
        )

    @classmethod
    def from_dicts(cls, values: Any) -> EffectMetadataStore:
        """Build a store from a portable list of dictionaries or a JSON string."""

        if values in (None, ""):
            return cls()
        if isinstance(values, str):
            try:
                parsed = json.loads(values)
            except json.JSONDecodeError as exc:
                raise ValueError("effect metadata must be valid JSON") from exc
        else:
            parsed = values
        if not isinstance(parsed, (list, tuple)):
            raise ValueError("effect metadata must be a list")
        return cls(EffectMetadata.from_dict(item) for item in parsed if isinstance(item, Mapping))

    def add(self, entry: EffectMetadata) -> None:
        """Add or replace an entry in the local cache."""

        self._entries[self._key(entry)] = entry

    def correct(self, entry: EffectMetadata) -> None:
        """Apply a configurable user correction without an external database."""

        prefix = (
            entry.effect.casefold(),
            (entry.entity_id or "").casefold(),
            (entry.device_model or "").casefold(),
        )
        for key in [key for key in self._entries if key[:3] == prefix]:
            self._entries.pop(key, None)
        self.add(replace(entry, source="user_correction"))

    def entries(self) -> tuple[EffectMetadata, ...]:
        return tuple(self._entries[key] for key in sorted(self._entries))

    def to_dicts(self) -> list[dict[str, Any]]:
        return [entry.to_dict() for entry in self.entries()]

    def has_metadata(
        self,
        *,
        entity_id: str | None = None,
        device_model: str | None = None,
        live_effects: Iterable[str] = (),
    ) -> bool:
        """Return whether any compatible entry describes a live effect."""

        live = {effect.casefold() for effect in live_effects}
        return any(
            entry.effect.casefold() in live
            and entry.matches_scope(entity_id=entity_id, device_model=device_model)
            for entry in self.entries()
        )

    def summary(
        self,
        *,
        entity_id: str | None = None,
        device_model: str | None = None,
        live_effects: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Return a bounded metadata status summary for capability facts."""

        live = {effect.casefold() for effect in live_effects}
        scoped = [
            entry
            for entry in self.entries()
            if entry.effect.casefold() in live
            and entry.matches_scope(entity_id=entity_id, device_model=device_model)
        ]
        return {
            "available": bool(scoped),
            "verification_counts": {s: sum(e.verification == s for e in scoped)
                                    for s in _VERIFICATION_LEVELS},
            "entries": len(scoped),
        }

    def is_compatible(
        self,
        effect: str,
        *,
        entity_id: str | None = None,
        device_model: str | None = None,
    ) -> bool:
        """Return whether an explicit model compatibility rule blocks the effect."""

        wanted = str(effect).strip().casefold()
        rules = []
        for entry in self.entries():
            if entry.effect.casefold() != wanted:
                continue
            if not entry.matches_identity(entity_id=entity_id, device_model=device_model):
                continue
            if entry.compatible_models is None:
                continue
            allowed = {model.casefold() for model in entry.compatible_models}
            rules.append(bool(device_model and device_model.casefold() in allowed))
        return not rules or any(rules)

    def filter(
        self,
        query: str,
        live_effects: Iterable[str],
        *,
        entity_id: str | None = None,
        device_model: str | None = None,
        exclude_phrases: Iterable[str] = (),
    ) -> MetadataFilterResult:
        """Deterministically filter live effect names by supplemental metadata."""

        constraints = _field_constraints(query)
        tokens = tuple(t for t in tokenize_query(query, exclude_phrases=exclude_phrases) if t not in _FIELD_NAMES)
        live = tuple(dict.fromkeys(str(effect) for effect in live_effects))
        metadata_available = self.has_metadata(
            entity_id=entity_id, device_model=device_model, live_effects=live
        )
        if re.search(r"\b(?:no|not|without|except|exclude|avoid|never)\b", query, re.I):
            return MetadataFilterResult(metadata_available=metadata_available, query_tokens=tokens)
        if not tokens:
            return MetadataFilterResult(
                candidates=(), metadata_available=metadata_available, query_tokens=()
            )

        best: dict[str, EffectCandidate] = {}
        for effect in live:
            key = effect.casefold()
            if not self.is_compatible(effect, entity_id=entity_id, device_model=device_model):
                continue
            scoped = [
                entry
                for entry in self.entries()
                if entry.effect.casefold() == key
                and entry.matches_scope(entity_id=entity_id, device_model=device_model)
            ]
            for entry in scoped:
                matched = tuple(
                    token for token in tokens if _attribute_match(entry, token, constraints.get(token))
                )
                if len(matched) != len(tokens):
                    continue
                candidate = EffectCandidate(
                    effect=effect,
                    verification=entry.verification,
                    source=entry.source,
                    score=_scope_rank(entry) * 1000 + len(matched) * 10 + entry.rank,
                    matched_tokens=matched,
                )
                current = best.get(key)
                if current is None or (
                    candidate.score,
                    _VERIFICATION_RANK[candidate.verification],
                    candidate.source,
                ) > (
                    current.score,
                    _VERIFICATION_RANK[current.verification],
                    current.source,
                ):
                    best[key] = candidate

            if not scoped:
                name_tokens = _tokens(effect)
                matched = tuple(
                    token for token in tokens if any(alias in name_tokens for alias in _aliases(token))
                )
                if len(matched) == len(tokens):
                    candidate = EffectCandidate(
                        effect=effect,
                        verification="unknown",
                        source="live_effect_name",
                        score=len(matched) * 10 + 1,
                        matched_tokens=matched,
                    )
                    current = best.get(key)
                    if current is None or candidate.score > current.score:
                        best[key] = candidate

        candidates = tuple(
            sorted(
                best.values(),
                key=lambda item: (-item.score, item.effect.casefold()),
            )
        )
        return MetadataFilterResult(
            candidates=candidates,
            metadata_available=metadata_available,
            query_tokens=tokens,
        )
