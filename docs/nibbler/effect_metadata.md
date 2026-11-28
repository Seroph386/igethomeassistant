# Supplemental lighting-effect metadata — Stage 4N addendum

Historical addendum. See [Stage 4N-R](stage4nr_review.md) for current
per-device model selection, per-candidate evidence and non-actionable fallback.

This document records the local Stage 4N foundation for semantic effect
discovery. It is design and synthetic-test evidence only. No production metadata
was collected, no installed script/automation was changed, and no device or
inference endpoint was contacted.

## Why this addendum exists

A read-only investigation of the installed Stage 4J lighting flow found a
name-only matching boundary:

- The live light state exposes an `effect_list` of names. The observed list did
  not contain a literal color word such as `pink` and carried no color, palette,
  theme, mood, animation, speed, description, verification or compatibility data.
- Scene definitions also stored effect names only.
- The installed discovery/resolver scripts compare a `search` value with effect
  names using static synonyms and intent maps. There is no semantic metadata
  lookup in that path.
- A synthetic pilot phrasing equivalent to “what effects have the color pink in
  them for the configured room?” did not match the installed sentence triggers.
- Logbook evidence showed discovery/apply chains, but raw Assist trace or tool
  argument payloads were not available through the installed MCP/HAB interfaces.
  The exact utterance and exact `search` value therefore remain unconfirmed.
- A local, model-scoped scene catalog showed that identical effect names can map
  to different scene IDs for different device models and did not expose color or
  palette semantics.

The conclusion is bounded: name-only catalog search cannot reliably answer a
semantic color/theme/mood question. The incorrect semantic conclusion appears to
have been produced after a narrow result set, but the exact route and tool
arguments were not observable.

## Architecture

### Authoritative data

- The live Home Assistant `effect_list` remains authoritative for which effect
  names exist.
- Metadata never creates an effect, widens authorization, calls a service or
  changes device state.
- The integration reads the live `effect_list` through a read-only provider. If
  the state is missing or has no usable `effect_list`, the configured effect
  list is used as the offline fallback.
- Pre-apply validation re-checks the live list and explicit model compatibility
  before any script call would be made.

### Supplemental metadata

`EffectMetadata` supports:

- `colors`, `palettes`, `themes`, `categories`, `moods`, `animation` and `speed`;
- a free-text `description`;
- `source` and `verification` (`verified`, `inferred` or `unknown`);
- optional `entity_id`, `device_model` and `compatible_models` scope;
- local `user_correction` entries that replace the matching scoped entry.

The metadata source is configurable through `effect_metadata_json`; the device
model used for explicit compatibility checks is configurable through
`device_model`. Both default to empty. No household value is embedded in code or
fixtures.

### Deterministic filtering

- Target labels are stripped before tokenization so “for the configured room”
  does not become a required metadata token.
- Generic language synonyms are applied only to query/attribute tokens. No
  household entity, label, endpoint or script is encoded in the synonym map.
- All query tokens must match a candidate’s supplemental attributes or its live
  effect name before any semantic ranking could run.
- Candidates are ordered by scope specificity, score, verification level and
  source. Entity/model-specific metadata takes precedence over generic metadata
  for the same live effect. Verification is reported as verified, inferred or
  unknown; it is never silently upgraded.
- A missing or empty metadata store reports unknown metadata and still presents
  the live effect names. Empty metadata never means “no effects”.
- Explicit `speed` and `animation` queries are kept distinct. A speed query
  matches the speed attribute; an animation query matches animation attributes.
- Discovery is presentation-only. It records ordered, single-use choices and
  never activates an effect.

### Unsupported query forms

Queries are AND-only: “pink or blue” is treated as requiring both attributes,
not as an OR query. Negative attribute queries containing “no”, “not”,
“without”, “except”, “exclude”, “avoid” or “never” return no actionable
candidates. The deterministic parser does not perform set subtraction or
negation, and this stage does not expand the semantic parser to add either form.
Ask for the positive attributes that are wanted instead.

### Configurable corrections

`EffectMetadataStore.correct()` is an in-memory, local correction mechanism. It
replaces entries with the same effect/entity/model scope and marks the result
`user_correction`. There is no external database and no persistence in this
stage. Configured metadata JSON is the durable input; corrections are transient.

## Synthetic acceptance coverage

`tests/test_effect_metadata.py` and
`tests/fixtures/effect_metadata.json` cover:

- verified color and palette queries (`pink`, `pink` plus `blue`);
- theme/category queries (`thunderstorm`, `weather thunderstorm`);
- mood and animation queries (`relaxing`, `slow transitions`);
- missing metadata still listing live names;
- inferred versus verified status being distinguishable;
- explicit device-model compatibility and incompatibility;
- local user corrections without an external database;
- discovery with no activation, no script call and no Ollama request;
- preservation of ordered follow-up choices;
- pre-apply revalidation when the live `effect_list` changes;
- pre-apply revalidation of the configured authorization boundary;
- semantic apply selection from metadata without a model request;
- the live `effect_list` overriding configured names when a provider is present.

All entities, effects, models and endpoints in those fixtures are synthetic.

## Unresolved evidence limits

- No production metadata was collected or installed.
- No exact Assist trace or raw tool-call argument payload was available, so the
  precise failing utterance and resolver `search` value remain unconfirmed.
- `verified` means the configured source explicitly claims verification. The
  foundation does not independently verify external catalogs.
- There is no persistence for corrections, no model-generated metadata and no
  background metadata refresh.
- Apply remains disabled in normalized settings and runtime configuration.

See `validation_results.md` for current local test results and
`remaining_limitations.md` for the live validation still required.
