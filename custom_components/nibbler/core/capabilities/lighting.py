"""Deterministic lighting capability handler for the offline harness.

No household entity ID, room name, label ID, endpoint or script ID is hard-coded
here. All of those values arrive through HandlerContext.
"""

from __future__ import annotations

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
from .base import CapabilityHandler, HandlerContext
from .metadata import MetadataFilterResult, tokenize_query

_EXPLICIT_TARGET_RE = re.compile(
    r"\b(?:for|on|in)\s+(?:the\s+)?"
    r"(?!them\b|it\b|this\b|that\b|there\b)"
    r"([a-z0-9][a-z0-9 _.-]*?)(?=\s+(?:to|with)\b|[?.!]|$)"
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

        if "effect" not in text:
            return None

        if any(word in text for word in ("list", "available", "what", "which", "show", "find")):
            return RouteCandidate(self.id, "discover")

        if re.match(r"^(?:please )?(?:set|change|use|switch|activate)\b", text):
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

        if re.search(r"\b(?:not|no|never|without|except|exclude|don t|dont|avoid|instead)\b", text):
            return Resolution(status="clarify", reason="negative_request",
                              prompt_text="Please specify the effect or attributes you want.")
        if candidate.action in ("apply", "followup") and context.config.get("apply_disabled"):
            return Resolution(status="refuse", reason="apply_disabled")
        if candidate.action in ("apply", "followup") and not auth.compatible:
            return Resolution(status="refuse", reason=auth.reason)

        explicit = self._explicit_target(text, context)
        if explicit.status == "refuse":
            return explicit

        if candidate.action == "discover":
            target = explicit.target or (session.last_target if session else None)
        elif candidate.action == "followup":
            target = (
                session.actionable_target
                if session is not None and session.has_valid_context_binding
                else None
            )
        else:
            # An apply never inherits display history. Only a current explicit
            # target or a caller/equipment-bound handoff may supply one.
            target = explicit.target or (
                session.actionable_target
                if session is not None and session.has_valid_context_binding
                else None
            )
        # Read-only local discovery is limited to the configured target set.
        allowed = (context.configured_authorization.effective_entities
                   if candidate.action == "discover" and context.config.get("discovery_from_config")
                   else auth.effective_entities)
        if target is None or target.entity_id not in allowed:
            if target is not None:
                return Resolution(status="refuse", reason="target is outside script authorization")
            return Resolution(
                status="clarify",
                reason="target_missing",
                prompt_text="Which room or light do you mean?",
            )

        if candidate.action == "discover":
            return await self._resolve_discovery(turn, target, context)

        if candidate.action == "followup":
            return self._resolve_followup(turn, session, target, context)

        return await self._resolve_apply(turn, explicit.target, session, context)

    async def validate(self, resolution: Resolution, context: HandlerContext) -> AuthorizationCheck:
        auth = context.execution_authorization()
        if resolution.target is None:
            return AuthorizationCheck(
                compatible=False,
                reason="resolution has no target",
                effective_entities=auth.effective_entities,
            )
        allowed = resolution.target.entity_id in auth.effective_entities
        compatible = bool(auth.compatible and allowed)
        reason = auth.reason if not auth.compatible or allowed else "target is outside script authorization"

        if compatible and resolution.effect_key:
            live_effects = self._live_effects(resolution.target, context)
            if live_effects is None:
                compatible = False
                reason = "live device capabilities unavailable"
            else:
                live = {effect.casefold() for effect in live_effects}
                if resolution.effect_key.casefold() not in live:
                    compatible = False
                    reason = "effect is no longer available on the live light"
            if compatible and context.effect_metadata is not None:
                if not context.effect_metadata.is_compatible(
                    resolution.effect_key,
                    entity_id=resolution.target.entity_id,
                    device_model=context.model_for(resolution.target.entity_id),
                ):
                    compatible = False
                    reason = "effect metadata is incompatible with this device model"

        return AuthorizationCheck(
            compatible=compatible,
            reason=reason,
            effective_entities=auth.effective_entities,
        )

    async def execute(self, resolution: Resolution, context: HandlerContext) -> ScriptResponse:
        if resolution.target is None or not resolution.effect_key:
            return ScriptResponse(status="error", message="incomplete resolution")
        script_key = resolution.script or "apply"
        if script_key not in context.scripts:
            return ScriptResponse(status="unavailable", message=f"unknown script key: {script_key}")
        domain, service = context.scripts[script_key]
        return await self._call(context,
            domain,
            service,
            target={"entity_id": resolution.target.entity_id},
            data={"effect": resolution.effect_key},
        )

    @staticmethod
    async def _call(context, domain, service, **kwargs) -> ScriptResponse:
        response = await context.hass.services.async_call(domain, service, **kwargs)
        if not isinstance(response, ScriptResponse) or not isinstance(response.data, dict) or not isinstance(response.message, str):
            return ScriptResponse(status="error", message="invalid script response")
        return response

    def _explicit_target(
        self, normalized: str, context: HandlerContext
    ) -> Resolution:
        if re.search(r"\bhere\b", normalized):
            return Resolution(status="refuse", reason="origin room is not available in the harness")

        match = _EXPLICIT_TARGET_RE.search(normalized)
        if match is None:
            return Resolution(status="ok")

        captured = match.group(1).strip()
        for label, target in sorted(
            context.known_targets.items(), key=lambda item: len(item[0]), reverse=True
        ):
            if captured == _normalized(label):
                return Resolution(status="ok", target=target)

        return Resolution(status="refuse", reason="explicit target is not recognized")

    async def _resolve_discovery(
        self, turn: TurnInput, target: TargetContext, context: HandlerContext
    ) -> Resolution:
        live_effects = self._live_effects(target, context)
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
            call = ScriptCall(
                domain=domain,
                service=service,
                target={"entity_id": target.entity_id},
            )
            script_calls = (call,)
            response = await self._call(context,
                domain, service, target=call.target
            )
            if response.status != "ok":
                return Resolution(
                    status="refuse"
                    if response.status in ("unauthorized", "unavailable")
                    else "clarify",
                    reason=response.message or f"discovery script returned {response.status}",
                    target=target,
                    script_calls=script_calls,
                )
            raw_effects = response.data.get("effects")
            if not isinstance(raw_effects, (list, tuple)) or not all(isinstance(x, str) for x in raw_effects):
                return Resolution(status="refuse", reason="invalid discovery response", target=target)

        max_choices = int(context.config.get("max_choices", 3))
        effects = [str(item) for item in raw_effects]
        if not effects:
            return Resolution(status="ok", target=target, prompt_text="The light reports an empty effect list.")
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
        labels = {c.effect: f"{c.effect} ({c.verification} metadata match)" for c in filter_result.candidates}
        if labels and filter_result.metadata_available:
            status_note += "; unclassified attributes may also match"
        return Resolution(
            status="ok",
            target=target,
            options=options,
            prompt_text=f"Available effects ({status_note}): " + ", ".join(labels.get(e, e) for e in effects) + "?",
            script_calls=script_calls,
        )

    @staticmethod
    def _live_effects(
        target: TargetContext, context: HandlerContext
    ) -> tuple[str, ...] | None:
        """Read the authoritative live effect list when a provider is present."""

        if context.live_effect_provider is None:
            return None
        try:
            live = context.live_effect_provider(target.entity_id)
        except (LookupError, TypeError, ValueError, OSError):
            live = None
        if not isinstance(live, (tuple, list)) or not all(isinstance(e, str) and e.strip() for e in live):
            return None
        return tuple(dict.fromkeys(live))

    @staticmethod
    def _metadata_filter(
        turn: TurnInput,
        effects: list[str],
        target: TargetContext,
        context: HandlerContext,
    ) -> MetadataFilterResult:
        """Filter live names by local metadata before any semantic classification."""

        if context.effect_metadata is None or not context.effect_metadata.entries():
            return MetadataFilterResult(
                query_tokens=tokenize_query(
                    turn.text, exclude_phrases=context.known_targets
                )
            )
        return context.effect_metadata.filter(
            turn.text,
            effects,
            entity_id=target.entity_id,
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

        choices = {choice.index: choice for choice in session.pending_choices}
        choice = choices.get(index)
        if choice is None:
            return Resolution(status="clarify", reason="ordinal_unknown", target=target)

        return Resolution(
            status="ok",
            target=target,
            effect_key=choice.effect_key,
            script="apply_one",
        )

    async def _resolve_apply(
        self,
        turn: TurnInput,
        explicit_target: TargetContext | None,
        session: SessionRecord | None,
        context: HandlerContext,
    ) -> Resolution:
        if explicit_target is None and turn.origin.kind != "user":
            return Resolution(
                status="refuse",
                reason="anonymous_contextual_effect_refused",
            )

        binding_target = (
            session.actionable_target
            if session is not None and session.has_valid_context_binding
            else None
        )
        target = explicit_target or binding_target
        effect_text = self._extract_effect(turn, target, context)

        if explicit_target is None and binding_target is not None and session:
            if session.pending_choices:
                presented = {
                    choice.effect_key.casefold() for choice in session.pending_choices
                }
                accepted = effect_text is not None and effect_text.casefold() in presented
            elif session.last_effect is not None:
                accepted = (
                    effect_text is not None
                    and effect_text.casefold()
                    == session.last_effect.resolved_effect.casefold()
                )
            else:
                accepted = False
            if not accepted:
                return Resolution(
                    status="clarify",
                    reason="effect_not_presented",
                    prompt_text="Please choose one of the listed effects.",
                )

        if target is None:
            return Resolution(
                status="clarify",
                reason="target_missing",
                prompt_text="Which room or light do you mean?",
            )

        if effect_text is None:
            suggestions = await self._resolve_discovery(turn, target, context)
            return Resolution(
                status="clarify",
                reason="effect_missing",
                target=target,
                prompt_text=suggestions.prompt_text or "Which effect should I use?",
                options=suggestions.options,
            )

        script_calls: tuple[ScriptCall, ...] = ()
        effect_key = effect_text
        if context.config.get("resolve_from_config"):
            for configured in context.effects:
                if configured.lower() == effect_text.lower():
                    effect_key = configured
                    break
        else:
            domain, service = context.scripts["resolve"]
            call = ScriptCall(
                domain=domain,
                service=service,
                target={"entity_id": target.entity_id},
                data={"search": effect_text},
            )
            script_calls = (call,)
            response = await self._call(context,
                domain, service, target=call.target, data=call.data
            )
            if response.status != "ok":
                return Resolution(
                    status="refuse"
                    if response.status in ("unauthorized", "unavailable")
                    else "clarify",
                    reason=response.message or f"resolve script returned {response.status}",
                    target=target,
                    script_calls=script_calls,
                )
            effect_key = response.data.get("effect")
            if not isinstance(effect_key, str) or effect_key.casefold() != effect_text.casefold():
                return Resolution(status="refuse", reason="invalid resolved effect", target=target)

        return Resolution(
            status="ok",
            target=target,
            effect_key=effect_key,
            script="apply",
            script_calls=script_calls,
        )

    @staticmethod
    def _extract_effect(
        turn: TurnInput, target: TargetContext | None, context: HandlerContext
    ) -> str | None:
        normalized = _normalized(turn.text)
        labels = [re.escape(_normalized(label)) for label, item in context.known_targets.items()
                  if target is not None and item.entity_id == target.entity_id]
        if labels:
            normalized = re.sub(r" (?:for|on|in) (?:the )?(?:" + "|".join(labels) + r")\.?$", "", normalized)
        # A partial name inside a descriptive, conditional or conflicting
        # request is not explicit delegation to select that effect.
        matches = [effect for effect in LightingHandler._live_effects(target, context) or ()
                   if re.fullmatch(r"(?:please )?(?:set|change|activate|use|switch) (?:the )?"
                                   r"(?:(?:lighting )?effect (?:to )?)?" + re.escape(_normalized(effect))
                                   + r"(?: (?:lighting )?effect)?\.?", normalized)]
        return matches[0] if len(matches) == 1 else None
