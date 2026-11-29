# Stage 4R — response policy and conversation ownership

Stage 4Q ended with bounded semantic inference and branch-only evidence. Stage 4R
adds a **separate, deterministic response policy** without giving inference,
authorization or execution any new authority.

## Response policy boundary

`custom_components/nibbler/core/response_policy.py` is a portable policy module.
It receives an already-completed `RouteDecision` and returns only a response
mode:

- `verbose` — keep the result-derived speech exactly as produced by execution.
- `concise_success` — speak only the configured short acknowledgement.
- `silent_same_area_observable_success` — emit empty speech.

The policy never selects a target, calls a service, opens a session, changes a
script result, asks a model or edits telemetry. `RouteDecision` gained
`response_mode` and `response_policy_evidence` beside the unchanged structured
result and telemetry fields.

Quiet success requires **all** of:

1. an `apply`/`followup` custom execution with `status == "ok"` and at least one
   accepted structured row;
2. every structured row accepted — no unauthorized, unexposed, unavailable,
   unsupported, failed or skipped targets;
3. a registered, known originating area from the satellite/device context;
4. every accepted target explicitly observable and in that same area.

An unknown satellite/device area, an ambiguous target or an unresolved entity
ID falls back to concise spoken success, never silence. A target outside the
originating area gets a concise spoken acknowledgement. Sensitive targets or
targets without explicit observability evidence keep the full report.
Failures, clarifications, discovery and refusals are never quieted, and the
default profile remains fully verbose.

`RouterConfig.from_dict()` reads a `response_policy` mapping, and the
integration config/options flow exposes a `response_mode` selector so a future
portable steering profile can enable this behavior without changing Household
aliases, labels, scripts or inference settings.

## Conversation ownership investigation

No unsupported interception was added. The current conversation entity receives
`ConversationInput`, converts it to `TurnInput`, invokes the router and emits
`decision.speech` in one `ConversationResult`. `ConversationInput` supplies
`satellite_id`, `device_id`, `conversation_id` and the authenticated user
context, but it does not expose an authoritative pipeline-vs-agent ownership bit;
the integration must therefore mark its own continuation turns explicitly.

Verified invariants in portable tests:

- a native command during a pending clarification disarms native pending
  context and returns native ownership with no custom script call;
- an agent-owned native turn delegates to native with empty speech, without
  entering the custom response policy;
- an authorization refusal remains terminal even on an agent-owned continuation;
- the same `conversation_id` with a different satellite does not inherit pending
  choices;
- custom execution and native ownership remain mutually exclusive.

Before removing the Stage 4O stale-context interlocks, a future change must
still satisfy native-first delegation, continuation ownership, recursion
prevention, independent authorization and session isolation in the real HA
conversation pipeline. Disarming pending context after a command reaches
Nibbler does not by itself resolve the native-first short-circuit risk.

## Verification

Generalized regressions use only synthetic entities, rooms, effects and
utterances. They cover quiet same-area success, concise other-area success,
unknown context, non-observable/sensitive targets, failures, discovery,
clarification, native delegation, terminal refusal and session isolation. No
real Ollama request, physical device action, Home Assistant restart or
production configuration change is part of this stage.

Branch CI evidence for `479f77e815b10ab6f5746ee27e4e80b8dc7e1746`:
`validate` check run `141397315991` in Actions run `46279208697` completed with
`success`. Local portable suite: 146 tests, `OK (skipped=16)`.
