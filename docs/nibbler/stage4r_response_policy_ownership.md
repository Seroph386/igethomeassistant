# Stage 4R — response policy and conversation ownership

Stage 4Q ended with bounded semantic inference and branch-only evidence. Stage 4R
adds a **separate, deterministic response policy** without giving inference,
authorization or execution any new authority.

## Accepted checkpoint and branch-history note

The accepted Stage 4R reference is
`62a64f4c030e647662faa98229051fcad866a268`, the documentation-only commit that
recorded final CI evidence for code state `8cb3193`. The mutable branch
`stage4r/response-policy-ownership` was subsequently advanced by an early Stage
4S contract commit, `8873076ff1c5f503a7055d76b17fb54973284c8a`, which was made
and pushed while that branch was still checked out. That commit is not part of
the accepted Stage 4R scope. Stage 4S continued from it on
`stage4s/inference-contract-performance`. The accepted reference remains the
direct parent of `8873076`, so no history was rewritten and no force-push or tag
is needed.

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

## Full runtime validation

The runtime-validation workflow now triggers on
`stage4r/response-policy-ownership` and runs both the real-HA isolated runtime
job and the pinned container startup smoke job on GitHub-hosted runners.
Objective 14 runs the quiet-success path through a real Assist `PipelineRun`
INTENT stage inside the disposable HA instance. It uses synthetic host facts and
a synthetic successful script response, then restores every patched object. It
checks that:

- the validated quiet policy was active in the live router for this objective;
  the fixture otherwise stays in `verbose` mode so earlier objectives are unaffected;
- a same-area observable apply completes with empty speech and an actual INTENT
  completion event;
- the accepted execution is not converted into pending continuation context;
- the next Assist request is answered normally after the empty-speech turn;
- no production gateway, model, service or device is contacted.

Config-flow selection of `response_mode` is covered by the portable unit suite
and a real-HA options-flow regression; the runtime objective installs the
validated policy directly into the live router
so that no config-entry reload replaces the instrumented runtime. Real satellite
TTS completion and the client's handling of empty speech remain owner validation
with the Atom Echo; the harness does not claim that proof.

### Final branch CI evidence

For commit `8cb31931c2b1becd414a782186f8b211210f321a` on
`stage4r/response-policy-ownership`, the full `Stage 4O/4R runtime validation`
Actions run `46284437529` completed with `success` for both jobs:

- `Real HA runtime on GitHub-hosted runner` check run `141413733754` — all
  Stage 4O/4R runtime objectives passed, including objective 14's real Assist
  INTENT lifecycle with empty speech, readback of the originating-user session,
  and readiness for the next request.
- `HA container import/startup smoke` check run `141413733968` — passed in the
  pinned HA 2026.11.3 container.

The separate `Validate` run `46284437614`, check run `141413734171`, also
completed with `success`. After the final commit, local portable checks were:
146 unittest tests `OK (skipped=16)`, replay `25/25`, offline benchmark `8/8`,
hygiene `129 files checked`, and a clean `git diff --check`.

These are branch-only results. No merge, pull request, tag, release, production
custom-integration install, production configuration change, Home Assistant
restart, device action or physical lighting test was performed for this stage.

## Ownership prerequisites still open

The real HA conversation entity hardcodes `invocation="unknown"` and
`agent_owned_continuation=False`; `ConversationInput` does not expose an
authoritative pipeline-versus-agent ownership bit. A native-first short-circuit
can also leave stale Nibbler pending context when a native command terminates
before the agent sees the turn. There is still no independent script-policy or
label verifier wired into the runtime, and no real speech-completion proof for
empty-speech delivery.

For those reasons all Stage 4O/4Q execution interlocks remain in force. Removing
them requires real-pipeline evidence for native-first delegation, continuation
ownership, recursion prevention, independent authorization and session
isolation. This stage only proves response steering after a successful custom
execution; it does not grant inference, authorization or execution authority.

## Related bounded inference evidence

A separate read-only real-Ollama evaluation is recorded in
`docs/nibbler/stage4q_real_ollama_evaluation.md`. It used synthetic scenarios,
sequential inference only, 57 full-benchmark requests plus a three-request
configuration probe, and made no Home Assistant service call, tool call, model
management call or production change.
