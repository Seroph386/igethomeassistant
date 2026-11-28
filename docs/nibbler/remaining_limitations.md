# Remaining limitations after Stage 4M

The harness is a design and regression tool, not a deployable integration.

## Installation and runtime

- There is no `custom_components/nibbler/` package yet. The current version is
  `0.0.0.dev0`; `v0.1.0` remains reserved for the first installable integration.
- UI config flow and options flow are modeled only as synthetic
  `RouterConfig` data. No HA config entry, options flow, entity or service is
  registered.
- Installing integration code under `custom_components/` would require a full
  Home Assistant restart and separate approval. That has not happened.
- Upgrade, migration and rollback procedures for a real integration are future
  work. HACS metadata, release automation and publication are deferred.
- Independently installable lighting capabilities are a packaging objective,
  not an artifact in this repository yet.

## Live validation not performed

- No production Home Assistant service call, device action, pipeline change,
  automation change, script change or Core restart occurred.
- No real Ollama endpoint was contacted. All inference is scripted mock JSON.
- No live Assist conversation, native MCP endpoint or conversation agent was
  exercised.
- No usable Game Room satellite was available, so positive physical-satellite
  validation is still outstanding.
- The two Stage 4J manual checks from the installation report remain for a
  separately approved live session:
  - “What lighting effects are available for Game Room?”
  - “What lighting effects are available here?”
  Their traces/run times still need to confirm local-only discovery, no apply
  branch, no Ollama call and no light state change.

## Handoff limitations

- In-memory sessions are intentionally lost on restart. The harness does not
  prove persistence, migration or long-lived continuity.
- Event handoff is same-instant only; HA's event bus has no replay. Missed or
  pre-listener events cannot seed a later turn.
- Helper-state handoff would require a separately approved automation change.
  The harness only writes FakeHass states.
- Handoff TTL and session TTL are synthetic values. Production values need
  live validation.
- The handoff does not make a satellite listen continuously. `continue_conversation`
  and session-state handoff are separate mechanisms.
- Chat-log marker recovery is a rejected feasibility model, not a production
  handoff.

## Inference and telemetry limitations

- Real model quality, token use, latency and context-window behavior were not
  measured. Comparable HA prompt-token telemetry was unavailable through
  Assist traces and was being investigated separately through Ollama logs.
- No assumption is made that 2048 tokens or a five-minute residency are
  optimal. Those values are configurable in the synthetic contract.
- Latency telemetry uses synthetic or injected clocks and bounded event names.
  It does not represent production performance.
- Native LLM tool providers and native MCP Assist endpoints were not used as a
  handoff mechanism; prior endpoint probes returned HTTP 404.

## Installation constraints

- HA Core updates remain blocked by the TP-Link TPAP override pinning Core
  2026.11.3. Any future integration work must be checked against the installed
  Core version before an installable package is attempted.
- Stage 4J remains the working rollback path and must stay unchanged until a
  separately approved replacement is installed and validated.

## Test environment

- `pytest` is unavailable in this environment, so Stage 4M uses Python's
  standard-library `unittest`.
- Integration tests for a future package must be run in a Home Assistant
  development environment with `pytest-homeassistant-custom-component`; no
  claim about those tests is made here.
- CI workflow definitions are present but were not executed remotely.
