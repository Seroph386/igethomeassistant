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

_EXPLICIT_TARGET_RE = re.compile(
    r"\b(?:for|on|in)\s+(?:the\s+)?([a-z0-9][a-z0-9 _.-]*?)(?=\s+(?:to|with)\b|[?.!]|$)"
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
    for word, value in _ORDINAL_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", normalized):
            return value
    match = re.search(r"\b([2-9])(?:st|nd|rd|th)?\s+(?:one|option|choice)\b", normalized)
    return int(match.group(1)) if match else None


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

        if _ordinal_index(text) is not None and session and session.pending_choices:
            return RouteCandidate(self.id, "followup")

        if "effect" not in text:
            return None

        if any(word in text for word in ("list", "available", "what")):
            return RouteCandidate(self.id, "discover")

        if any(word in text for word in ("set", "change", "use", "switch", "activate")):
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

        if candidate.action in ("apply", "followup") and not auth.compatible:
            return Resolution(status="refuse", reason=auth.reason)

        explicit = self._explicit_target(text, context)
        if explicit.status == "refuse":
            return explicit

        target = explicit.target or (session.last_target if session else None)
        if target is None or target.entity_id not in auth.effective_entities:
            if target is not None and target.entity_id not in auth.effective_entities:
                return Resolution(status="refuse", reason="target is outside script authorization")
            return Resolution(
                status="clarify",
                reason="target_missing",
                prompt_text="Which room or light do you mean?",
            )

        if candidate.action == "discover":
            return await self._resolve_discovery(target, context)

        if candidate.action == "followup":
            return self._resolve_followup(turn, session, target, context)

        return await self._resolve_apply(text, target, context)

    async def validate(self, resolution: Resolution, context: HandlerContext) -> AuthorizationCheck:
        auth = context.authorization_check()
        if resolution.target is None:
            return AuthorizationCheck(
                compatible=False,
                reason="resolution has no target",
                effective_entities=auth.effective_entities,
            )
        allowed = resolution.target.entity_id in auth.effective_entities
        return AuthorizationCheck(
            compatible=bool(auth.compatible and allowed),
            reason=auth.reason if auth.compatible else "target is outside script authorization",
            effective_entities=auth.effective_entities,
        )

    async def execute(self, resolution: Resolution, context: HandlerContext) -> ScriptResponse:
        if resolution.target is None or not resolution.effect_key:
            return ScriptResponse(status="error", message="incomplete resolution")
        script_key = resolution.script or "apply"
        if script_key not in context.scripts:
            return ScriptResponse(status="unavailable", message=f"unknown script key: {script_key}")
        domain, service = context.scripts[script_key]
        return await context.hass.services.async_call(
            domain,
            service,
            target={"entity_id": resolution.target.entity_id},
            data={"effect": resolution.effect_key},
        )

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
        self, target: TargetContext, context: HandlerContext
    ) -> Resolution:
        domain, service = context.scripts["discovery"]
        call = ScriptCall(
            domain=domain,
            service=service,
            target={"entity_id": target.entity_id},
        )
        response = await context.hass.services.async_call(domain, service, target=call.target)
        if response.status != "ok":
            return Resolution(
                status="refuse" if response.status in ("unauthorized", "unavailable") else "clarify",
                reason=response.message or f"discovery script returned {response.status}",
                target=target,
                script_calls=(call,),
            )

        raw_effects = response.data.get("effects", list(context.effects))
        max_choices = int(context.config.get("max_choices", 3))
        effects = [str(item) for item in raw_effects][:max_choices]
        options = tuple(
            Choice(index=index, label=effect, effect_key=effect)
            for index, effect in enumerate(effects, start=1)
        )
        return Resolution(
            status="ok",
            target=target,
            options=options,
            prompt_text="Choose " + ", ".join(effects) + "?",
            script_calls=(call,),
        )

    def _resolve_followup(
        self,
        turn: TurnInput,
        session: SessionRecord | None,
        target: TargetContext,
        context: HandlerContext,
    ) -> Resolution:
        if turn.origin.kind == "anonymous":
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
        self, normalized: str, target: TargetContext, context: HandlerContext
    ) -> Resolution:
        effect_text = self._extract_effect(normalized, context)
        if effect_text is None:
            return Resolution(
                status="clarify",
                reason="effect_missing",
                target=target,
                prompt_text="Which effect should I use?",
            )

        domain, service = context.scripts["resolve"]
        call = ScriptCall(
            domain=domain,
            service=service,
            target={"entity_id": target.entity_id},
            data={"search": effect_text},
        )
        response = await context.hass.services.async_call(
            domain, service, target=call.target, data=call.data
        )
        if response.status != "ok":
            return Resolution(
                status="refuse" if response.status in ("unauthorized", "unavailable") else "clarify",
                reason=response.message or f"resolve script returned {response.status}",
                target=target,
                script_calls=(call,),
            )

        effect_key = str(response.data.get("effect", effect_text))
        return Resolution(
            status="ok",
            target=target,
            effect_key=effect_key,
            script="apply",
            script_calls=(call,),
        )

    @staticmethod
    def _extract_effect(normalized: str, context: HandlerContext) -> str | None:
        for effect in sorted(context.effects, key=len, reverse=True):
            if re.search(rf"(?<!\w){re.escape(effect.lower())}(?!\w)", normalized):
                return effect
        return None
