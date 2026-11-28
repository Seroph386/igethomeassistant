# Proposed Nibbler integration implementation plan

This is a **proposal only**. Stage 4M stops at the offline harness. Every item
below that touches Home Assistant requires separate review, explicit approval
and verification before it is performed.

## Guiding constraints

- Keep Stage 4J, the four lighting scripts, authorization enforcement, entity
  IDs, device IDs and the Assist pipeline unchanged until a replacement is
  fully validated.
- Continue to develop in `igethomeassistant`; reserve
  `custom_components/nibbler/` and `v0.1.0` for the first installable package.
- No Stage 5 work, publication, HACS metadata or release automation.
- Preserve local processing and configured Nibbler server settings.

## Phase 1 — package skeleton and config flow

1. Create `custom_components/nibbler/` with a complete `manifest.json` and
   `__init__.py`.
2. Add a config flow for the Ollama base URL, model, context size, temperature,
   max predicted tokens and keep-alive. Store no credentials in YAML or
   fixtures.
3. Add an options flow for authorization source, target labels, known target
   labels, effects and session TTL.
4. Implement `async_setup_entry` and `async_unload_entry` using the plural,
   awaited `hass.config_entries.async_forward_entry_setups` form.

Validation: config flow loads, options round-trip, unload is clean. This phase
requires a full Home Assistant restart and approval.

Rollback: remove the newly created integration directory and restart only after
approval; Stage 4J remains installed and untouched.

## Phase 2 — conversation entity and deterministic router

1. Register `conversation.nibbler_context` as the planned native-first agent.
2. Port the deterministic router from `harness/router.py` into integration code,
   keeping the same invocation and execution-owner model.
3. Preserve the distinction between normal pipeline calls, direct conversation
   calls and agent-owned continuation.
4. Ensure sentence triggers are not assumed to run during agent-owned
   continuation; provide explicit native delegation there.

Validation: synthetic tests first, then a separately approved pipeline test
using a non-production target. Do not change the existing pipeline during this
stage.

## Phase 3 — capability adapters

1. Port the capability provider interface and lighting handler to integration
   code.
2. Map the four lighting scripts through configuration, never hard-coded IDs.
3. Verify configured authorization against script-enforced authorization before
   apply is enabled; allowlists may only restrict.
4. Keep explicit-target precedence, invalid-target refusal and anonymous
   ordinal refusal.

Validation: discovery-only path first; apply only after authorization agreement
is proven. No device-domain calls from the agent itself.

## Phase 4 — structured handoff and session manager

1. Define the production handoff schema from `harness/contracts.py`.
2. Implement session state keyed by conversation ID plus caller/origin.
3. Implement command, discovery, clarification and refusal handling with
   `event_id` dedupe and short TTL.
4. Invalidate actionable context after refusal or authorization failure.
5. Add the helper-state bridge only after a separate automation change is
   reviewed and approved. Treat internal events as same-instant notifications,
   not replayable state.

Validation: replay the Stage 4M required-case matrix against integration code in
a Home Assistant development environment, then perform bounded live session
tests with a synthetic or non-sensitive target.

## Phase 5 — Ollama client and telemetry

1. Port the tool-free structured classifier with configurable model, context,
   temperature, max predicted tokens and keep-alive.
2. Validate every response against the strict schema before it can route.
3. Keep Ollama out of all device-control and authorization decisions.
4. Add redacted, bounded telemetry with spans and event names; never log raw
   wording, credentials, endpoints or entity IDs.

Validation: mocked tests plus a separately approved local Ollama test. Measure
actual token and latency behavior instead of assuming 2048 tokens or a
five-minute residency.

## Phase 6 — installable validation and packaging

1. Add integration tests using `pytest-homeassistant-custom-component` in a
   development checkout.
2. Document installation, configuration, upgrade and rollback.
3. Keep `0.1.0` discovery-only; defer controlled apply to `0.2.0` and contextual
   follow-ups to `0.3.0`.
4. Add HACS metadata and release automation only after an installable package
   passes validation.

## Current status

None of Phase 1–6 has been implemented in production. The offline harness in
this repository is the specification and regression baseline for that future
work.
