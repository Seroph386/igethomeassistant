# Remaining limitations after Stage 4N

These are the limitations of the **earlier review snapshot**. In Stage 4N-R
all public outcome writes are denied, apply is always disabled and no live
script/label verifier is claimed. Statements below about accepted outcome
writes or conditionally enabled apply no longer describe the current runtime;
see [current limitations and evidence](stage4nr_review.md).

Stage 4N created a local integration foundation, not an installed or live-tested
replacement for Stage 4J.

## Installation and runtime

- `custom_components/nibbler/` now exists with a manifest, lifecycle, config and
  options flows, a selectable conversation entity, a structured outcome action,
  runtime adapters and the shared portable core.
- The integration has **not** been copied into the production custom-components
  directory, no config entry has been created, and Home Assistant has not been restarted or
  reloaded. The version remains `0.0.0.dev0`; `v0.1.0` is still reserved for the
  first installable release.
- Apply routes are forced off in normalized settings and runtime config. There
  is no controlled apply phase in this foundation.
- Upgrade, migration and rollback procedures for a real integration are future
  work. HACS metadata, release automation and publication are deferred.
- Lighting capabilities are shared with the harness but are not independently
  packaged or installed as a separate integration.

## Test-environment boundary

- Portable stdlib tests are synthetic: they use `FakeHass`, recorded script
  calls and scripted classification. They do not prove HA runtime compatibility.
- A real HA 2026.11.3 import/signature test environment was created in an
  isolated Python 3.14.2 venv under `/data/v2/cache/opencode/`. It verifies real
  HA classes and in-memory runtime behavior, but it is not a full HA test
  harness and not a live instance.
- `pytest-homeassistant-custom-component` is not usable here: the published
  release checked (`0.13.375`) pins Home Assistant `2026.10.4`, while this stage
  requires `2026.11.3`. No matching published plugin release was found.
- The system Python is 3.13.5; HA 2026.11.3 requires Python >=3.14.2. The
  temporary venv solved the import blocker but is not part of the repository.
- No development dependencies were installed into production Home Assistant.
- `pytest` is unavailable in the system environment, so portable tests use
  standard-library `unittest`. CI workflow definitions were not executed
  remotely.

## Live validation not performed

- No production Home Assistant service call, device action, pipeline change,
  automation change, script change or Core restart occurred.
- No real Ollama endpoint was contacted. All inference is scripted mock JSON.
- No live Assist conversation, native MCP endpoint or configured conversation
  agent was exercised.
- No usable physical satellite in the configured test room was available, so
  positive physical-satellite validation is still outstanding.
- The two Stage 4J manual checks from the installation report remain for a
  separately approved live session:
  - “What lighting effects are available for <configured room>?”
  - “What lighting effects are available here?”
  Their traces/run times still need to confirm local-only discovery, no apply
  branch, no Ollama call and no light state change.

## Authorization and handoff limitations

- The integration declares the script-enforced authorization boundary from
  config entry data; it does not introspect the four installed scripts. A future
  installable stage must separately verify that the configured source and
  authorized entity IDs still agree with live script enforcement.
- Allowlists may only narrow that declared boundary. They cannot expand it.
- `nibbler.record_outcome` accepts only a validated structured envelope. It does
  not authorize a device action and cannot be used as a general service bridge.
- In-memory sessions and outcome records are intentionally lost on restart. No
  persistence, migration or long-lived continuity is proven.
- Event handoff is same-instant only; HA's event bus has no replay. Missed or
  pre-listener events cannot seed a later turn.
- The public `nibbler.record_outcome` service rejects all callers because no
  independent outcome producer is attested. In-process outcome records bind
  named user origins to a caller and hardware origins to equipment only.
- Real `ConversationInput` does not expose invocation source or continuation
  ownership, so the adapter reports `invocation="unknown"` and
  `agent_owned_continuation=False`. Pipeline, direct and agent-owned turns must
  be distinguished in the isolated runtime, not inferred from hardware IDs.
- A client account or hardware ID on a shared voice appliance authenticates the
  client or identifies the equipment; it cannot identify the speaker.
- Helper-state handoff would require a separately approved automation change.
  The integration foundation does not write helper state.
- Handoff TTL and session TTL are configurable but have not been tuned with live
  turns.
- The handoff does not make a satellite listen continuously. `continue_conversation`
  and session-state handoff are separate mechanisms.
- Chat-log marker recovery remains a rejected feasibility model, not a
  production handoff.

## Supplemental effect metadata

- No production metadata was collected or installed. The acceptance fixture is
  synthetic and contains no household values.
- The live HA `effect_list` remains authoritative. Metadata only supplements it
  with colors, palettes, themes, categories, moods, animation, speed,
  descriptions, verification state and model compatibility.
- `verified`, `inferred` and `unknown` are reported distinctly. `verified` means
  the configured source claims verification; the foundation does not
  independently validate external catalogs.
- User corrections are in-memory only. Persistent corrections require a
  separately approved configuration or storage design.
- The exact Assist trace and raw tool-call arguments for the original semantic
  discovery failure were unavailable. The precise utterance and resolver
  `search` value remain unconfirmed.
- Apply routes remain disabled, so the pre-apply metadata and authorization
  rechecks are contract-level behavior, not a live device validation.

## Inference and telemetry limitations

- Real model quality, token use, latency and context-window behavior were not
  measured. Comparable HA prompt-token telemetry was unavailable through Assist
  traces and was being investigated separately through Ollama logs.
- No assumption is made that 2048 tokens or a five-minute residency are
  optimal. The values are configurable in the shared contract.
- Latency telemetry uses bounded event names and injected clocks. It does not
  represent production performance.
- Native LLM tool providers and native MCP Assist endpoints were not used as a
  handoff mechanism; prior endpoint probes returned HTTP 404.

## Installation constraints

- HA Core updates remain blocked by the TP-Link TPAP override pinning Core
  2026.11.3. Any future integration work must be checked against the installed
  Core version before an installable package is attempted.
- Stage 4J remains the working rollback path and must stay unchanged until a
  separately approved replacement is installed and validated.
