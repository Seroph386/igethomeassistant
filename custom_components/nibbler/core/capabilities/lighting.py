"""Deterministic lighting capability handler for the offline harness.

No household entity ID, room name, label ID, endpoint or script ID is hard-coded
here. All of those values arrive through HandlerContext.
"""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Any

from ..models import (
    AuthorizationCheck,
    Choice,
    Resolution,
    RouteCandidate,
    ScriptCall,
    ScriptResponse,
    SessionRecord,
    TargetContext,
    TurnInput,
)
from ..semantic import InferenceProposal
from ..targets import EntityFacts, TargetCatalog, TargetSelection
from .base import CapabilityHandler, HandlerContext
from .metadata import MetadataFilterResult, tokenize_query

_EXPLICIT_TARGET_RE = re.compile(
    r"\b(?:for|on|in)\s+(?:the\s+)?"
    r"(?!them\b|it\b|this\b|that\b|there\b)"
    r"([a-z0-9][a-z0-9 _.-]*?)(?=\s+(?:to|with)\b|[?.!]|$)"
)
_ACTION_VERB_RE = re.compile(
    r"^(?:please\s+)?(?:set|change|use|switch|activate|apply)\b"
)
_NEGATIVE_RE = re.compile(
    r"\b(?:not|no|never|without|except|exclude|don t|dont|avoid|instead)\b"
)
_ORDINAL_WORDS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
}


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", " ", text.lower()).strip()


def _ordinal_index(normalized: str) -> int | None:
    match = re.fullmatch(
        r"(?:please )?(?:(?:choose|select|use|apply) )?(?:the )?"
        r"(first|second|third|1st|2nd|3rd|[4-9]th|10th)(?: (?:one|option|choice))?(?: please)?",
        normalized.rstrip("."),
    )
    if not match:
        return None
    return _ORDINAL_WORDS.get(match[1]) or int(match[1][:-2])


def _has_dynamic_targets(context: HandlerContext) -> bool:
    return any(
        (
            context.entity_facts_provider,
            context.entity_ids_provider,
            context.area_entities_provider,
            context.area_name_provider,
            context.satellite_area_provider,
        )
    )


def _selection_metadata(selection: TargetSelection) -> dict[str, Any]:
    return {
        "members": tuple(item.to_dict() for item in selection.members),
        "target_kind": selection.kind,
        "target_selector": selection.selector,
        "context_source": selection.source,
        "clear_context": selection.source not in ("handoff", "configured", "stage4j"),
    }


class LightingHandler(CapabilityHandler):
    domain = "light"
    id = "lighting"

    async def capabilities(self, context: HandlerContext) -> dict[str, Any]:
        facts = context.capability_facts()
        facts["domain"] = self.domain
        return facts

    async def match(
        self, turn: TurnInput, session: SessionRecord | None, context: HandlerContext
    ) -> RouteCandidate | None:
        text = _normalized(turn.text)

        if _ordinal_index(text) is not None and session and session.single_use_token:
            return RouteCandidate(self.id, "followup")

        if "effect" in text:
            if any(word in text for word in ("list", "available", "what", "which", "show", "find")):
                return RouteCandidate(self.id, "discover")
            if _ACTION_VERB_RE.match(text):
                return RouteCandidate(self.id, "apply")
            return None

        # Ordinary phrasing such as "set the lights to <effect>" has no effect
        # keyword. Claim it only when the exact supported value is known; this
        # keeps brightness, colour and unrelated lighting commands with native
        # intents instead of guessing.
        if _ACTION_VERB_RE.match(text) and re.search(r"\b(?:light|lights|lighting)\b", text):
            if self._extract_effect(turn, None, context) is not None:
                return RouteCandidate(self.id, "apply")
        return None

    async def resolve(
        self,
        candidate: RouteCandidate,
        turn: TurnInput,
        session: SessionRecord | None,
        context: HandlerContext,
    ) -> Resolution:
        auth = context.authorization_check()
        text = _normalized(turn.text)

        if _NEGATIVE_RE.search(text):
            return Resolution(
                status="clarify", reason="negative_request", clear_context=True,
                prompt_text="Please specify the effect or attributes you want.",
            )
        if candidate.action in ("apply", "followup") and context.config.get("apply_disabled"):
            return Resolution(status="refuse", reason="apply_disabled")
        if candidate.action in ("apply", "followup") and not auth.compatible:
            return Resolution(status="refuse", reason=auth.reason)

        explicit_text = self._explicit_target_text(text)
        if "here" in text.split() and not explicit_text and not _has_dynamic_targets(context):
            return Resolution(status="refuse", reason="origin room is not available in the harness")

        selection: TargetSelection | None = None
        meta: dict[str, Any] = {}
        explicit_target: TargetContext | None = None

        if candidate.action in ("apply", "discover") and (
            explicit_text or _has_dynamic_targets(context)
        ):
            catalog = self._catalog(context, auth, candidate.action)
            selection = catalog.resolve(
                turn=turn,
                text=None if "here" in text.split() and not explicit_text else explicit_text,
                action=candidate.action,
                source="explicit",
                implicit_area=not explicit_text,
            )
            meta = _selection_metadata(selection)
            if selection.status == "refuse":
                reason = selection.reason
                if explicit_text and reason == "target_not_recognized":
                    # Preserve the established refusal contract for a named
                    # target that is neither configured nor dynamically known.
                    reason = "explicit target is not recognized"
                return replace(Resolution(
                    status="refuse", reason=reason,
                    target=selection.to_context() if selection.selector else None,
                ), **meta)
            if selection.status == "clarify":
                return replace(Resolution(
                    status="clarify", reason=selection.reason, clear_context=True,
                    prompt_text="Which room or light do you mean?",
                ), **meta)
            explicit_target = selection.to_context()
        elif explicit_text:
            legacy = self._explicit_target(explicit_text, context)
            if legacy.status == "refuse":
                return legacy
            explicit_target = legacy.target

        allowed = (
            context.configured_authorization.effective_entities
            if candidate.action == "discover" and context.config.get("discovery_from_config")
            else auth.effective_entities
        )
        if candidate.action == "discover":
            target = explicit_target or (session.last_target if session else None)
        elif candidate.action == "followup":
            target = (
                session.actionable_target
                if session is not None and session.has_valid_context_binding
                else None
            )
        else:
            binding_target = (
                session.actionable_target
                if session is not None and session.has_valid_context_binding
                else None
            )
            target = explicit_target or binding_target

        # Authorization is checked before effect resolution for every source,
        # including a caller/equipment-bound handoff. Discovery uses its own
        # independently configured boundary.
        if target is not None and not self._target_allowed(
            target, selection, allowed, context, candidate.action
        ):
            return replace(Resolution(
                status="refuse", reason="target is outside script authorization",
                target=target,
            ), **meta)

        if candidate.action == "discover":
            if target is None:
                return Resolution(
                    status="clarify", reason="target_missing",
                    prompt_text="Which room or light do you mean?",
                )
            return replace(
                await self._resolve_discovery(
                    turn, target, context,
                    tuple(
                        member.to_dict() if hasattr(member, "to_dict") else dict(member)
                        for member in selection.members
                    ) if selection is not None else (),
                ), **meta
            )

        if candidate.action == "followup":
            if target is None:
                return Resolution(status="clarify", reason="context_missing", target=None)
            return replace(self._resolve_followup(turn, session, target, context), **meta)

        if target is None:
            return Resolution(
                status="clarify", reason="target_missing",
                prompt_text="Which room or light do you mean?",
            )
        result = await self._resolve_apply(turn, target, explicit_target, session, context)
        if (
            result.status == "ok"
            and result.effect_key
            and selection is not None
            and selection.status == "ok"
            and context.entity_facts_provider is not None
        ):
            # Independent capability evidence is checked against every eligible
            # physical member, not just the selector.
            filtered = TargetCatalog.apply_effect_support(
                selection, context.entity_facts_provider, result.effect_key
            )
            meta = _selection_metadata(filtered)
            result = replace(result, **meta)
            if filtered.status == "refuse":
                result = replace(result, status="refuse", reason=filtered.reason)
        return replace(result, **meta)

    async def resolve_proposal(
        self,
        proposal: InferenceProposal,
        turn: TurnInput,
        session: SessionRecord | None,
        context: HandlerContext,
    ) -> Resolution:
        """Turn a validated semantic proposal into a deterministic resolution.

        The proposal supplies only a target name and an exact candidate value.
        Exposure, authorization, live capability and script selection stay with
        the host and handler.
        """

        auth = context.authorization_check()
        if proposal.intent == "apply" and context.config.get("apply_disabled"):
            return Resolution(status="refuse", reason="apply_disabled")
        if proposal.intent in ("apply", "discover") and not auth.compatible:
            return Resolution(status="refuse", reason=auth.reason)

        action = "apply" if proposal.intent == "apply" else "discover"
        catalog = self._catalog(context, auth, action)
        selection = catalog.resolve(
            turn=turn,
            text=None if proposal.uses_context else proposal.target_text,
            action=action,
            source="satellite" if proposal.uses_context else "explicit",
            implicit_area=proposal.uses_context,
        )
        meta = _selection_metadata(selection)
        if selection.status == "refuse":
            return replace(Resolution(
                status="refuse", reason=selection.reason,
                target=selection.to_context() if selection.selector else None,
            ), **meta)
        if selection.status == "clarify":
            return replace(Resolution(
                status="clarify", reason=selection.reason, clear_context=True,
                prompt_text="Which room or light do you mean?",
            ), **meta)

        target = selection.to_context()
        allowed = (
            context.configured_authorization.effective_entities
            if action == "discover" and context.config.get("discovery_from_config")
            else auth.effective_entities
        )
        if not self._target_allowed(target, selection, allowed, context, action):
            return replace(Resolution(
                status="refuse", reason="target is outside script authorization",
                target=target,
            ), **meta)

        if action == "discover":
            return replace(
                await self._resolve_discovery(
                    turn, target, context,
                    tuple(member.to_dict() for member in selection.members),
                ), **meta
            )

        result = Resolution(
            status="ok", target=target, effect_key=proposal.value, script="apply",
            match_type=proposal.match_type,
        )
        if proposal.value and context.entity_facts_provider is not None:
            filtered = TargetCatalog.apply_effect_support(
                selection, context.entity_facts_provider, proposal.value
            )
            meta = _selection_metadata(filtered)
            if filtered.status == "refuse":
                return replace(
                    Resolution(status="refuse", reason=filtered.reason, target=target),
                    **meta,
                )
        return replace(result, **meta)

    @staticmethod
    def _catalog(
        context: HandlerContext, auth: AuthorizationCheck, action: str
    ) -> TargetCatalog:
        discovery_allowed = (
            context.configured_authorization.effective_entities
            if context.config.get("discovery_from_config")
            else auth.effective_entities
        )
        return TargetCatalog(
            known_targets=context.known_targets,
            authorized=auth.effective_entities,
            discovery_authorized=discovery_allowed,
            entity_facts=context.entity_facts_provider,
            entity_ids=context.entity_ids_provider,
            area_entities=context.area_entities_provider,
            area_name=context.area_name_provider,
            satellite_area=context.satellite_area_provider,
        )

    def _target_allowed(
        self,
        target: TargetContext,
        selection: TargetSelection | None,
        allowed: frozenset[str],
        context: HandlerContext,
        action: str,
    ) -> bool:
        if selection is not None and selection.members:
            return any(
                member["status"] == "eligible" and member["entity_id"] in allowed
                for member in (item.to_dict() for item in selection.members)
            )
        if ":" not in target.entity_id:
            return target.entity_id in allowed
        # A stored area/group selector is not itself an authorized light.
        # Resolve its current physical members before allowing any follow-up.
        kind, selector = target.entity_id.split(":", 1)
        rebuilt = TargetCatalog(
            known_targets=context.known_targets,
            authorized=allowed,
            discovery_authorized=allowed,
            entity_facts=context.entity_facts_provider,
            entity_ids=context.entity_ids_provider,
            area_entities=context.area_entities_provider,
            area_name=context.area_name_provider,
            satellite_area=context.satellite_area_provider,
        ).resolve(
            turn=None,
            text=f"{kind}:{selector}",
            action=action,
            source="configured",
            implicit_area=False,
        )
        return rebuilt.status == "ok" and bool(rebuilt.eligible) and all(
            entity_id in allowed for entity_id in rebuilt.eligible
        )

    async def validate(self, resolution: Resolution, context: HandlerContext) -> AuthorizationCheck:
        auth = context.execution_authorization()
        if not auth.compatible:
            return auth
        if resolution.target is None:
            return AuthorizationCheck(
                compatible=False, reason="resolution has no target",
                effective_entities=auth.effective_entities,
            )

        if resolution.members:
            eligible = tuple(
                str(member.get("entity_id") or "")
                for member in resolution.members
                if member.get("status") == "eligible"
            )
            if not eligible or any(entity_id not in auth.effective_entities for entity_id in eligible):
                return AuthorizationCheck(
                    compatible=False, reason="resolved member is outside script authorization",
                    effective_entities=auth.effective_entities,
                )
            check_ids = eligible
        elif ":" in resolution.target.entity_id:
            # A selector is not an authorized light. Rebuild its physical
            # members from live facts so a saved area/group choice cannot
            # bypass per-member authorization or capability checks.
            kind, selector = resolution.target.entity_id.split(":", 1)
            selection = self._catalog(context, auth, "apply").resolve(
                turn=None,
                text=f"{kind}:{selector}",
                action="apply",
                source="configured",
                implicit_area=False,
            )
            eligible = selection.eligible
            if (
                selection.status != "ok"
                or not eligible
                or any(entity_id not in auth.effective_entities for entity_id in eligible)
            ):
                return AuthorizationCheck(
                    compatible=False, reason="target is outside script authorization",
                    effective_entities=auth.effective_entities,
                )
            check_ids = eligible
        else:
            if resolution.target.entity_id not in auth.effective_entities:
                return AuthorizationCheck(
                    compatible=False, reason="target is outside script authorization",
                    effective_entities=auth.effective_entities,
                )
            check_ids = (resolution.target.entity_id,)

        if not auth.compatible:
            return AuthorizationCheck(False, auth.reason, auth.effective_entities)

        if resolution.effect_key:
            wanted = resolution.effect_key.casefold()
            for entity_id in check_ids:
                live_effects = self._live_effects_for_entity(entity_id, context)
                if live_effects is None:
                    return AuthorizationCheck(
                        False, "live device capabilities unavailable", auth.effective_entities
                    )
                if wanted not in {effect.casefold() for effect in live_effects}:
                    return AuthorizationCheck(
                        False, "effect is no longer available on the live light",
                        auth.effective_entities,
                    )
                if context.effect_metadata is not None and not context.effect_metadata.is_compatible(
                    resolution.effect_key,
                    entity_id=entity_id,
                    device_model=context.model_for(entity_id),
                ):
                    return AuthorizationCheck(
                        False, "effect metadata is incompatible with this device model",
                        auth.effective_entities,
                    )

        return AuthorizationCheck(True, auth.reason, auth.effective_entities)

    async def execute(self, resolution: Resolution, context: HandlerContext) -> ScriptResponse:
        if resolution.target is None or not resolution.effect_key:
            return ScriptResponse(status="error", message="incomplete resolution")
        script_key = resolution.script or "apply"
        if script_key not in context.scripts:
            return ScriptResponse(status="unavailable", message=f"unknown script key: {script_key}")
        domain, service = context.scripts[script_key]
        return await self._call(context, domain, service,
            target={"entity_id": resolution.target.entity_id},
            data={"effect": resolution.effect_key},
        )

    @staticmethod
    async def _call(context, domain, service, **kwargs) -> ScriptResponse:
        response = await context.hass.services.async_call(domain, service, **kwargs)
        if not isinstance(response, ScriptResponse) or not isinstance(response.data, dict) or not isinstance(response.message, str):
            return ScriptResponse(status="error", message="invalid script response")
        return response

    @staticmethod
    def _explicit_target_text(normalized: str) -> str | None:
        match = _EXPLICIT_TARGET_RE.search(normalized)
        if match is None:
            return None
        captured = match.group(1).strip()
        # "here" is an origin fact supplied by the satellite adapter, never a
        # household-specific target name.
        return None if captured == "here" else captured

    def _explicit_target(
        self, captured: str, context: HandlerContext
    ) -> Resolution:
        for label, target in sorted(
            context.known_targets.items(), key=lambda item: len(item[0]), reverse=True
        ):
            if _normalized(captured) == _normalized(label):
                return Resolution(status="ok", target=target)
        return Resolution(status="refuse", reason="explicit target is not recognized")

    async def _resolve_discovery(
        self,
        turn: TurnInput,
        target: TargetContext,
        context: HandlerContext,
        members: tuple[dict[str, Any], ...] = (),
    ) -> Resolution:
        live_effects = self._live_effects(target, context)
        if live_effects is None and members and context.config.get("discovery_from_config"):
            live_effects = self._effects_for_members(members, context)
        script_calls: tuple[ScriptCall, ...] = ()
        if context.config.get("discovery_from_config"):
            if live_effects is None:
                cached = context.live_effects if context.live_effects is not None else context.effects
                return Resolution(status="ok", target=target, prompt_text=(
                    "Live capabilities unavailable. Configured or cached names (not selectable): "
                    + ", ".join(cached[:context.config.get("max_choices", 3)]) if cached
                    else "Live capabilities unavailable; no current effect list."))
            raw_effects = live_effects
        else:
            domain, service = context.scripts["discovery"]
            call = ScriptCall(domain=domain, service=service,
                              target={"entity_id": target.entity_id})
            script_calls = (call,)
            response = await self._call(context, domain, service, target=call.target)
            if response.status != "ok":
                return Resolution(
                    status="refuse"
                    if response.status in ("unauthorized", "unavailable")
                    else "clarify",
                    reason=response.message or f"discovery script returned {response.status}",
                    target=target, script_calls=script_calls,
                )
            raw_effects = response.data.get("effects")
            if not isinstance(raw_effects, (list, tuple)) or not all(
                isinstance(item, str) for item in raw_effects
            ):
                return Resolution(status="refuse", reason="invalid discovery response",
                                  target=target, script_calls=script_calls)

        max_choices = int(context.config.get("max_choices", 3))
        effects = [str(item) for item in raw_effects]
        if not effects:
            return Resolution(status="ok", target=target,
                              prompt_text="The light reports an empty effect list.")
        filter_result = self._metadata_filter(turn, effects, target, context)
        status_note = "unclassified metadata"
        if filter_result.query_tokens:
            if filter_result.candidates and filter_result.metadata_available:
                effects = [candidate.effect for candidate in filter_result.candidates]
                status_note = "matching effects"
            elif filter_result.candidates:
                effects = [candidate.effect for candidate in filter_result.candidates]
                status_note = "metadata unavailable; showing live names"
            elif filter_result.metadata_available:
                status_note = "no documented match; other attributes may be unknown; showing live names"
            else:
                status_note = "metadata unavailable; showing live names"
        effects = effects[:max_choices]
        options = tuple(
            Choice(index=index, label=effect, effect_key=effect)
            for index, effect in enumerate(effects, start=1)
        )
        labels = {choice.effect: f"{choice.effect} ({choice.verification} metadata match)"
                  for choice in filter_result.candidates}
        if labels and filter_result.metadata_available:
            status_note += "; unclassified attributes may also match"
        return Resolution(
            status="ok", target=target, options=options,
            prompt_text=f"Available effects ({status_note}): "
                        + ", ".join(labels.get(effect, effect) for effect in effects) + "?",
            script_calls=script_calls,
        )

    @staticmethod
    def _live_effects_for_entity(entity_id: str, context: HandlerContext) -> tuple[str, ...] | None:
        if context.live_effect_provider is None:
            return None
        try:
            live = context.live_effect_provider(entity_id)
        except (LookupError, TypeError, ValueError, OSError):
            return None
        if not isinstance(live, (tuple, list)) or not all(
            isinstance(effect, str) and effect.strip() for effect in live
        ):
            return None
        return tuple(dict.fromkeys(live))

    @classmethod
    def _effects_for_members(
        cls, members: tuple[dict[str, Any], ...], context: HandlerContext
    ) -> tuple[str, ...] | None:
        """Collect live capabilities from eligible physical members only."""

        collected: list[str] = []
        for member in members:
            if member.get("status") != "eligible":
                continue
            entity_id = str(member.get("entity_id") or "")
            if not entity_id:
                continue
            effects = cls._live_effects_for_entity(entity_id, context)
            if effects:
                collected.extend(effects)
        return tuple(dict.fromkeys(collected)) or None

    @classmethod
    def _live_effects(cls, target: TargetContext | None, context: HandlerContext) -> tuple[str, ...] | None:
        if target is None or ":" in target.entity_id:
            return None
        return cls._live_effects_for_entity(target.entity_id, context)

    @staticmethod
    def _metadata_filter(
        turn: TurnInput,
        effects: list[str],
        target: TargetContext,
        context: HandlerContext,
    ) -> MetadataFilterResult:
        if context.effect_metadata is None or not context.effect_metadata.entries():
            return MetadataFilterResult(
                query_tokens=tokenize_query(turn.text, exclude_phrases=context.known_targets)
            )
        return context.effect_metadata.filter(
            turn.text, effects, entity_id=target.entity_id,
            device_model=context.model_for(target.entity_id),
            exclude_phrases=context.known_targets,
        )

    def _resolve_followup(
        self,
        turn: TurnInput,
        session: SessionRecord | None,
        target: TargetContext,
        context: HandlerContext,
    ) -> Resolution:
        if turn.origin.kind != "user":
            return Resolution(
                status="refuse",
                reason="anonymous shared satellite cannot execute an ordinal choice",
                target=target,
            )
        index = _ordinal_index(_normalized(turn.text))
        if index is None or session is None:
            return Resolution(status="clarify", reason="ordinal_missing", target=target)
        choice = {option.index: option for option in session.pending_choices}.get(index)
        if choice is None:
            return Resolution(status="clarify", reason="ordinal_unknown", target=target)
        return Resolution(status="ok", target=target, effect_key=choice.effect_key,
                          script="apply_one")

    async def _resolve_apply(
        self,
        turn: TurnInput,
        target: TargetContext,
        explicit_target: TargetContext | None,
        session: SessionRecord | None,
        context: HandlerContext,
    ) -> Resolution:
        if explicit_target is None and turn.origin.kind != "user":
            return Resolution(status="refuse", reason="anonymous_contextual_effect_refused")
        effect_text = self._extract_effect(turn, target, context)

        if explicit_target is None and session is not None and session.pending_choices:
            presented = {choice.effect_key.casefold() for choice in session.pending_choices}
            accepted = effect_text is not None and effect_text.casefold() in presented
            if not accepted:
                return Resolution(
                    status="clarify", reason="effect_not_presented", target=target,
                    prompt_text="Please choose one of the listed effects.",
                )
        elif explicit_target is None and session is not None and session.last_effect is not None:
            accepted = (
                effect_text is not None
                and effect_text.casefold() == session.last_effect.resolved_effect.casefold()
            )
            if not accepted:
                return Resolution(
                    status="clarify", reason="effect_not_presented", target=target,
                    prompt_text="Please choose one of the listed effects.",
                )
        elif explicit_target is None and session is not None:
            return Resolution(
                status="clarify", reason="effect_not_presented", target=target,
                prompt_text="Please choose one of the listed effects.",
            )

        if effect_text is None:
            suggestions = await self._resolve_discovery(turn, target, context)
            return Resolution(
                status="clarify", reason="effect_missing", target=target,
                prompt_text=suggestions.prompt_text or "Which effect should I use?",
                options=suggestions.options, script_calls=suggestions.script_calls,
            )

        effect_key = effect_text
        script_calls: tuple[ScriptCall, ...] = ()
        if context.config.get("resolve_from_config"):
            for configured in context.effects:
                if configured.lower() == effect_text.lower():
                    effect_key = configured
                    break
        else:
            domain, service = context.scripts["resolve"]
            call = ScriptCall(domain=domain, service=service,
                              target={"entity_id": target.entity_id},
                              data={"search": effect_text})
            script_calls = (call,)
            response = await self._call(context, domain, service,
                                        target=call.target, data=call.data)
            if response.status != "ok":
                return Resolution(
                    status="refuse"
                    if response.status in ("unauthorized", "unavailable")
                    else "clarify",
                    reason=response.message or f"resolve script returned {response.status}",
                    target=target, script_calls=script_calls,
                )
            resolved = response.data.get("effect")
            if not isinstance(resolved, str) or resolved.casefold() != effect_text.casefold():
                return Resolution(status="refuse", reason="invalid resolved effect",
                                  target=target, script_calls=script_calls)
            effect_key = resolved

        return Resolution(status="ok", target=target, effect_key=effect_key,
                          script="apply", script_calls=script_calls)

    @classmethod
    def _candidate_effects(
        cls, target: TargetContext | None, context: HandlerContext
    ) -> tuple[str, ...]:
        live = cls._live_effects(target, context)
        if live:
            return live
        if context.live_effects:
            return context.live_effects
        return context.effects

    @classmethod
    def _extract_effect(
        cls, turn: TurnInput, target: TargetContext | None, context: HandlerContext
    ) -> str | None:
        cleaned = _normalized(turn.text)
        phrases: list[str] = []
        if target is not None:
            phrases.extend((target.original_text, target.friendly_name, target.entity_id))
        for label, item in context.known_targets.items():
            phrases.extend((label, item.friendly_name, item.entity_id))
        for phrase in phrases:
            key = _normalized(phrase)
            if key:
                cleaned = re.sub(rf"(?<!\w){re.escape(key)}(?!\w)", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if "to" not in cleaned.split() and "effect" not in cleaned:
            return None

        matches: list[str] = []
        for effect in cls._candidate_effects(target, context):
            key = _normalized(effect)
            if not key:
                continue
            if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", cleaned):
                matches.append(effect)
        unique = sorted(set(matches), key=lambda effect: len(_normalized(effect)), reverse=True)
        if not unique:
            return None
        # An exact supported value takes precedence over an inferred equivalent.
        # A shorter value contained by another present value is not a second
        # independent match; genuinely distinct values remain ambiguous.
        unambiguous = [
            effect for effect in unique
            if not any(
                effect != other and _normalized(effect) in _normalized(other)
                for other in unique
            )
        ]
        return unambiguous[0] if len(unambiguous) == 1 else None
