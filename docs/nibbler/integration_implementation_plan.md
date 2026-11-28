# Nibbler integration implementation status — Stage 4N

Historical foundation report. [Stage 4N-R](stage4nr_review.md) supersedes the
execution, producer-trust, caller identity and live capability behavior below.

Stage 4N created a local, installable-package skeleton under
`custom_components/nibbler/`. It was **not installed into production Home
Assistant**, no config entry was created, no pipeline was changed, and no device
or Ollama request was made. Stage 4J remains the installed rollback path.

The portable implementation lives once in `custom_components/nibbler/core/`.
`nibbler_core/` and the old `harness/*.py` paths are compatibility shims, so the
offline harness and the integration cannot drift apart.

## Guiding constraints still in force

- Preserve Stage 4J, the four lighting scripts, authorization enforcement,
  entity IDs, device IDs and Assist pipelines until a replacement is fully
  validated.
- Keep household values, endpoints, labels, scripts and entity IDs in config
  entry data; no hardcoded household values or credentials in code or fixtures.
- No Stage 5, publication, HACS metadata or release automation.
- Version remains `0.0.0.dev0`; `v0.1.0` is still reserved for the first
  installable release.
- Local processing first: deterministic routes and local authorization checks
  decide; Ollama is only a bounded classifier and is mocked in this stage.

## Implemented foundation

### Package lifecycle and flows

- `manifest.json` declares a config flow and the `conversation` dependency.
- `__init__.py` provides `async_setup`, `async_setup_entry`,
  `async_unload_entry` and `async_reload_entry` using the plural, awaited
  `async_forward_entry_setups` / `async_unload_platforms` APIs.
- `config_flow.py` validates connection and authorization settings without any
  network probe. Authorization source is a configurable `label:<id>` string.
- `options_flow.py` edits mutable settings, cannot widen the stored
  authorization boundary or endpoint, and relies on the entry update listener
  for reload.

### Conversation entity and routing

- `conversation.py` adds one selectable, tool-free `ConversationEntity` per
  config entry, with `ConversationEntityFeature(0)`.
- It converts real `ConversationInput` into the shared `TurnInput`, keeping
  conversation, origin, equipment and caller identities separate. Hardware IDs
  identify origin equipment only; they never establish a speaker identity.
- `core/router.py` remains deterministic-first. A new opt-in
  `read_handoff_on_direct` flag lets the integration consume its own structured
  outcomes on an agent-owned turn; the harness default remains unchanged.
- Apply routes are forced off in normalized settings and in the runtime. Native
  commands are delegated and never executed by this agent.

### Capabilities and authorization

- The capability-provider interface and lighting handler are shared from
  `core/capabilities/`.
- Discovery and effect resolution come from configured effects; no script call
  is needed for discovery-only behavior.
- The live HA `effect_list` is read through a read-only provider and takes
  precedence over configured names. Missing state falls back to configuration.
- Supplemental metadata is filtered deterministically before any semantic
  ranking. See `effect_metadata.md`.
- Configured allowlists may only narrow the configured script boundary.
- Explicit targets win; invalid or unauthorized explicit targets never fall
  back to remembered context; anonymous shared satellites cannot execute
  ordinal choices.

### Structured outcome ingestion and sessions

- `nibbler.record_outcome` is registered with
  `SupportsResponse.OPTIONAL` and a strict `voluptuous` schema.
- `outcomes.py` validates, deduplicates, acknowledges and expires structured
  outcomes in memory, keyed by conversation, origin, originating equipment and
  authenticated caller. Bounded dedupe state is pruned on the same TTL as
  records.
- The public `nibbler.record_outcome` service rejects every caller: no
  independently attested outcome producer is installed. Only trusted in-process
  code can write the entry's `OutcomeStore`; a named user origin supplied to
  that store is treated as a caller identity, while hardware origins remain
  equipment identities.
- The outcome store is also a router handoff transport: the matching turn reads
  it once, then the event is marked delivered. Session state separately records
  the processed event ID.
- Refusal outcomes require a reason and invalidate actionable context; no
  handoff grants execution authority.

### Inference and telemetry

- Runtime uses the shared `FakeOllamaClient` with an empty response list. No
  HTTP client, endpoint request, real model call or tool call exists in this
  integration stage.
- Bounded telemetry and strict Ollama response validation remain in the shared
  core. Raw wording, endpoints and entity IDs are not logged by the integration.

## Validation performed

See `validation_results.md` for commands and results. In short, the portable
suite, 25 fixture replays, real-HA import/signature tests, hygiene check,
compilation and diff check all passed locally.

## Still deferred

- No production install, config entry, pipeline selection, live Assist session
  or real device state change.
- No full `pytest-homeassistant-custom-component` suite against HA 2026.11.3;
  the published plugin pins an older Core version. See
  `remaining_limitations.md`.
- Production effect-metadata collection, independent verification of catalogs
  and persistent user corrections are not part of this foundation.
- Controlled apply, contextual follow-ups beyond the foundation, HACS metadata,
  release automation and `v0.1.0` publication are future stages.
