# Stage 4L/4M architecture decisions

Status: **design decisions implemented only inside the offline harness**. No
Home Assistant configuration, pipeline, automation, script, integration, device
or Ollama server was changed. Stage 5 is out of scope.

## Repository and release

- Keep the harness and all design work in the existing public
  `igethomeassistant` repository under GPL-3.0. The repository decision is
  retained, not replaced.
- `custom_components/nibbler/` remains a future path only. The current harness
  is pre-alpha (`0.0.0.dev0`) and is not installable.
- `v0.1.0` is reserved for the first installable integration.
- Independently installable lighting capabilities are a future packaging
  objective. HACS metadata, release automation and publication stay deferred
  until an installable integration exists and is validated.

## Runtime shape

- The future agent is a native-first `conversation.nibbler_context` entity.
- A deterministic router runs first. Ollama is consulted only for bounded
  semantic classification among already-presented candidates.
- Ollama receives no Home Assistant tools and cannot name entity IDs, services,
  scripts or targets. Its response is schema-validated before routing.
- Capabilities are provided through a domain-independent handler interface.
  The lighting handler is the first implementation; all targets, labels,
  scripts, effects and endpoints come from configuration, never from code.
- There is no LLM device-control tool path.

## Structured handoff and sessions

- Handoff envelopes have four kinds: `command`, `discovery`, `clarification`
  and `refusal`. Each has an `event_id`, a conversation/caller binding and a
  short TTL.
- Handoff is advisory context only. It never grants authority to execute, and
  every execution re-checks the existing script-enforced authorization.
- Session state is keyed by `conversation_id` plus caller/origin key. There is
  no household-wide “last target” variable.
- Command handoffs record a service-accepted target and effect. Clarification
  handoffs preserve ordered, single-use choices. Refusal handoffs invalidate
  all actionable context.
- Duplicate event IDs are ignored. Missing, mismatched, expired or dropped
  events seed nothing.
- Helper-state handoff is the recommended bridge from a future Stage 4J-style
  deterministic automation to the agent. It requires a separately approved
  automation change later.
- An internal Home Assistant event is useful as a same-instant notification
  only. It has no replay, so it cannot by itself carry context into a later
  turn. A missed event is simply missed.
- In-agent structured state is appropriate after the agent owns the turn; it
  is lost on restart in this harness.
- A machine-readable marker in assistant text is rejected for normal use: it
  is user-visible and would require parsing private text conventions. The
  production router does not parse assistant responses or LLM conversation
  history.
- Session-state handoff is distinct from `continue_conversation`. A handoff
  does not reserve, extend or imply continuous satellite listening.

## Invocation and execution ownership

- Normal pipeline calls, direct conversation API calls and agent-owned
  continuations are modeled separately.
- Stage 4J sentence triggers belong to the normal pipeline path. Once the
  conversation agent owns the next turn, sentence triggers and local intents
  are skipped; native commands must be explicitly delegated.
- A direct conversation API call cannot rely on pipeline-only sentence triggers.
- Every decision has exactly one `execution_owner`: `none`, `native` or
  `custom`. Native and custom paths cannot both execute the same request.
- Unrelated native commands during pending clarification are passed to the
  native path and do not consume pending choices.

## Authorization

- Compatibility option 2 is implemented: configured authorization must agree
  with the authorization enforced by the existing scripts before apply is
  enabled.
- Configured allowlists may restrict the script boundary but can never expand
  it. A mismatch disables apply.
- Explicit targets always win. Invalid or unauthorized explicit targets are
  refused and never fall back to remembered, handoff or satellite-derived
  context.
- Anonymous shared callers cannot execute ordinal choices.

## Inference configuration

- Model, context size, temperature, max predicted tokens and keep-alive are
  configurable through the synthetic configuration contract.
- The harness does not assume a 2048-token context window or a five-minute
  model residency are optimal. Existing Nibbler server settings are preserved
  rather than overwritten.
- All Ollama requests are mocked. No endpoint is contacted in Stage 4M.

## Telemetry and privacy

- Routing telemetry records bounded spans and event names with an injectable
  clock. No production latency is claimed.
- Telemetry never includes raw wording, credentials, entity IDs or endpoints.
- Fixtures and docs contain only synthetic identifiers and invalid endpoints.

## Scope boundaries

- Stage 4J, the four lighting scripts, their authorization enforcement, all
  entity/device IDs and the Assist pipeline remain installed and unchanged.
- No live service call, device action, pipeline change, Core restart, commit,
  push, merge, tag or publication is part of this stage.
