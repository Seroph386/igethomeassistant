# Stage 4N-R remediation report

Status: **local remediation only**. The Stage 4N architecture remains accepted,
but the integration is **not approved for deployment**. Apply stays
unconditionally disabled, inference stays mocked, and no production Home
Assistant instance, device, script, automation, label, pipeline, config entry or
Ollama endpoint was changed. Stage 5 and Stage 4O remain out of scope.

This report supersedes the pre-remediation `review/independent-findings.md`,
`review/remaining-limitations.md`, and the older Stage 4N reports for the
behaviors named below. The historical reports remain useful as the record of
what the reviewer saw.

## Validation evidence and actual results

| Check | Actual result |
|---|---|
| `python3 -B -m unittest discover -s tests -t .` | 92 tests, OK; 16 HA-only tests skipped on Python 3.13.5 |
| `/data/v2/cache/opencode/nibbler-ha314-venv/bin/python -B -m unittest discover -s tests -t .` | 92 tests, OK, 0 skipped on Python 3.14.2 with isolated Home Assistant 2026.11.3 |
| `python3 -B -m harness.replay` | 25/25 unchanged fixtures passed |
| `python3 scripts/check_hygiene.py` | hygiene ok; 111 files checked |
| `python3 -m compileall -q custom_components/nibbler harness nibbler_core tests scripts` | clean |
| `git diff --check` | clean |

The portable suite uses synthetic `FakeHass`, recorded script calls and scripted
model JSON. The HA suite imports real HA classes and constants but uses
in-memory adapters; it is not a full `pytest-homeassistant-custom-component`
harness and not a live instance. The 25 fixture files and Stage 4M assertions
were not modified; replay behavior changed only through the shared core and the
fixture runner's simulated live state.

## Finding-by-finding evidence

### R1 — Ordinal choice collided with a native-looking command

- **Root cause:** A pending displayed list made a bare ordinal such as “the
  first one” actionable even when an intervening utterance was a native device
  command (“Turn off the first light”). Display history remained indistinguishable
  from a live execution token.
- **Corrected source location:** `core/router.py` native-hint precedence and
  narrow affirmative ordinal grammar; `core/capabilities/lighting.py::_ordinal_index`;
  `core/session.py::disarm`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_native_ordinal_command_disarms_choice`
  plus fixture `harness/fixtures/25_native_during_pending_clarification.json`.
- **Actual result:** PASS. The native-looking turn is routed to the pipeline,
  neither turn reports custom execution, no service is called, and the session
  token is cleared. Fixture 25 still displays the two historical choices.
- **Remaining limitation:** Native ownership is synthetic in fixtures; real HA
  does not expose whether the pipeline handled the command before the agent.

### R2 — Concurrent duplicate ordinal could execute twice

- **Root cause:** The single-use token was consumed after a service coroutine
  yielded, so two overlapping turns could both pass validation.
- **Corrected source location:** `core/session.py::turn_lock` and
  `core/session.py::reserve`; `core/router.py::_execute_validated`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_concurrent_choice_reserved_before_delayed_service`.
- **Actual result:** PASS. With the first service call deliberately delayed, the
  second overlapping turn reports `execution_owner="none"`; exactly one service
  call is recorded.
- **Remaining limitation:** Striped locks serialize unrelated keys that hash to
  the same stripe; this costs latency but cannot share session state.

### R3 — Configured authorization could expand the effective boundary

- **Root cause:** Only declared configured/script boundaries were compared. A
  missing independent enforcement fact, a changed live label, or a configured
  allowlist larger than the real policy could still produce a compatible result.
- **Corrected source location:** `core/authorization.py::verify_authorization`;
  `core/capabilities/base.py::HandlerContext::execution_authorization`;
  `core/capabilities/lighting.py::LightingHandler::validate`.
- **Named regression test:**
  `tests/test_stage4nr.py::IndependentPolicyAndMetadataTests::test_membership_requires_independent_nonexpanding_policy`
  and `tests/test_effect_metadata.py::MetadataRoutingTests::test_pre_apply_revalidates_authorization_boundary`.
- **Actual result:** PASS. Expanded, partially restricted and missing policy
  cases are all incompatible with no effective entities; the changed-target
  routing case refuses with no service call.
- **Remaining limitation:** The installed scripts and labels were not inspected.
  The production adapter supplies no policy or label provider, so execution is
  refused rather than trusting configuration.

### R4 — Shared hardware or device identity was treated as a speaker

- **Root cause:** A client account or hardware ID on a voice appliance was
  interpreted as a named user, allowing shared-device turns to inherit caller
  authority.
- **Corrected source location:** `conversation.py::_origin_for`; `core/models.py::TurnInput`
  keeps `device_id` and `satellite_id` separate from `Origin`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_originating_hardware_is_not_a_speaker`
  and `tests/test_ha_api_compatibility.py::HARealApiCompatibilityTests::test_ha_invocation_and_speaker_evidence`.
- **Actual result:** PASS. Satellite, device and device-plus-client-account turns
  are all `Origin(kind="anonymous")`; ordinal execution is refused while both
  IDs remain visible on the turn.
- **Remaining limitation:** HA cannot attest who actually spoke. Positive
  physical speaker attribution still needs separate hardware evidence.

### R5 — Model output could establish action intent

- **Root cause:** A model response alone could supply a follow-up choice even
  when the user text was negated, ambiguous, low-confidence or referred to a
  different choice.
- **Corrected source location:** `core/router.py::_handle_unmatched` local
  affirmative pattern and consistency checks; `core/router.py::_execute_validated`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_model_cannot_establish_or_override_choice_intent`.
- **Actual result:** PASS. Negation, zero confidence, conflicting index, and two
  named effects all produce no execution and no service call.
- **Remaining limitation:** The accepted affirmative grammar is intentionally
  narrow. Richer phrasing requires a separately approved design, not model
  authority.

### R6 — Configured or cached effect names acted as a live capability fallback

- **Root cause:** A missing or empty live `effect_list` could be replaced with
  configured names, then made selectable and executable.
- **Corrected source location:** `core/capabilities/lighting.py::_live_effects`
  and `_resolve_discovery`; `runtime.py::_ha_live_effects`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_empty_unavailable_and_cached_catalogs`,
  `tests/test_effect_metadata.py::MetadataRoutingTests::test_live_effect_list_is_authoritative`,
  and `tests/test_ha_api_compatibility.py::HARealApiCompatibilityTests::test_model_and_live_state_are_per_device`.
- **Actual result:** PASS. An explicitly empty live list is displayed as empty;
  an unavailable or missing state returns no live capability and no pending
  choices. The HA test distinguishes `()` from `None` and treats an
  `unavailable` state with stale attributes as unavailable.
- **Remaining limitation:** Configured names are informational only. Real device
  state changes between validation and a future real dispatch remain outside
  this offline stage.

### R7 — Any service caller could claim an outcome producer identity

- **Root cause:** The earlier service checked matching names when present but
  had no independent attestation that the caller was a script outcome producer.
- **Corrected source location:** `service.py::async_record_outcome`, `strings.json`
  and `services.yaml` service description; `runtime.py::NibblerRuntime` keeps
  only trusted in-process store access.
- **Named regression test:**
  `tests/test_ha_api_compatibility.py::HARealApiCompatibilityTests::test_record_outcome_rejects_unverified_callers`
  and `test_runtime_interlocks_and_histories`.
- **Actual result:** PASS. Matching, mismatched and contextless callers all
  receive `No verified outcome producer is installed`; the acknowledged store
  snapshot stays empty and no device action occurs.
- **Remaining limitation:** Public outcome ingestion is intentionally absent.
  A future trusted producer requires a separately verified boundary.

### R8 — Verification was collapsed from mixed-confidence candidates

- **Root cause:** A single aggregate speech label could describe several
  candidates with different verification levels.
- **Corrected source location:** `core/capabilities/metadata.py::EffectCandidate`;
  `core/capabilities/lighting.py::_resolve_discovery` per-candidate labels.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_mixed_evidence_and_negation` and
  `tests/test_effect_metadata.py::EffectMetadataStoreTests::test_inferred_and_verified_entries_are_distinguished`.
- **Actual result:** PASS. Each of three candidates is spoken with its own
  `verified`, `inferred` or `unknown` label; inferred entries are not promoted
  to verified.
- **Remaining limitation:** `verified` still means “the configured source
  claims verification”; no external catalog was independently checked.

### R9 — A configured model was applied to every device

- **Root cause:** A single `device_model` option leaked across targets.
- **Corrected source location:** `core/capabilities/base.py::HandlerContext::model_for`;
  `runtime.py::_device_model`; `core/capabilities/metadata.py::EffectMetadata::matches_scope`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_model_choice_rechecks_current_authority_and_capability`
  and `IndependentPolicyAndMetadataTests::test_scoped_and_incomplete_evidence`,
  plus HA `test_model_and_live_state_are_per_device`.
- **Actual result:** PASS. Revoking the per-target provider prevents execution;
  metadata scoped to one model is excluded for another; HA registry lookup
  returns `MODEL-A`/`MODEL-B` for their own entities and `None` for a missing
  entity.
- **Remaining limitation:** The legacy single-value field remains only for
  one-target synthetic fixtures. Production values come from the HA device
  registry, not a configured hint.

### R10 — Attribute types were conflated by free-text matching

- **Root cause:** A value in a description or theme could satisfy a color or
  speed query.
- **Corrected source location:** `core/capabilities/metadata.py::_FIELD_NAMES`,
  `_field_constraints` and `_attribute_match`.
- **Named regression test:**
  `tests/test_stage4nr.py::IndependentPolicyAndMetadataTests::test_scoped_and_incomplete_evidence`.
- **Actual result:** PASS. `theme fuchsia` matches the theme entry while
  `color fuchsia` matches none, and a description-only `D` is not returned for
  a pink query.
- **Remaining limitation:** Vocabulary aliases are generic and local; unusual
  attribute vocabulary needs explicit metadata rather than inference.

### R11 — Unknown or incomplete metadata was treated as no effects

- **Root cause:** Absence of metadata could be read as a negative match.
- **Corrected source location:** `core/capabilities/metadata.py::EffectMetadataStore::filter`,
  `has_metadata` and `summary`; `core/capabilities/lighting.py::_resolve_discovery`.
- **Named regression test:**
  `tests/test_effect_metadata.py::EffectMetadataStoreTests::test_missing_metadata_is_unknown_not_no_effects`
  and `MetadataRoutingTests::test_missing_metadata_still_lists_live_effects`.
- **Actual result:** PASS. Candidates are labeled `unknown`, the speech says
  metadata is unavailable rather than “no effects”, and live names remain
  listed but not executable without a choice.
- **Remaining limitation:** Unknown attributes may still match; the UI says so
  explicitly instead of claiming completeness.

### R12 — The first semantic match could be applied automatically

- **Root cause:** A descriptive apply request could resolve directly to one
  metadata-ranked effect.
- **Corrected source location:** `core/capabilities/lighting.py::_extract_effect`
  strict full-name match and `_resolve_apply` clarification fallback.
- **Named regression test:**
  `tests/test_effect_metadata.py::MetadataRoutingTests::test_semantic_apply_asks_for_a_choice_without_llama`.
- **Actual result:** PASS. `Set a pink and blue effect for Test Room` asks for a
  choice, presents the ordered candidate, calls no apply script and requests no
  model inference.
- **Remaining limitation:** This is deliberate fail-closed behavior; semantic
  one-click apply remains a future policy decision.

### R13 — Mixed-confidence matches needed per-candidate evidence

- **Root cause:** Ranking by score did not preserve each candidate's own
  verification state in user-visible output.
- **Corrected source location:** `core/capabilities/metadata.py::EffectCandidate`
  and `core/capabilities/lighting.py::_resolve_discovery` labels.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_mixed_evidence_and_negation`.
- **Actual result:** PASS. The three synthetic candidates are each spoken with
  their own verification level and none reaches a service call.
- **Remaining limitation:** Ranking still uses verification as a tie-breaker;
  it does not create authority or imply correctness.

### R14 — Unknown model identity still allowed scoped metadata

- **Root cause:** An entry with no reliable model context could be treated as
  applicable.
- **Corrected source location:** `core/capabilities/metadata.py::EffectMetadata::matches_scope`;
  `core/capabilities/base.py::HandlerContext::model_for`.
- **Named regression test:**
  `tests/test_stage4nr.py::IndependentPolicyAndMetadataTests::test_scoped_and_incomplete_evidence`
  and HA `test_model_and_live_state_are_per_device`.
- **Actual result:** PASS. Model-A-only entry `A` is excluded when no model is
  supplied; a missing HA registry entity yields `None`; no service call is made.
- **Remaining limitation:** No live registry was mutated or installed; lookup
  behavior is verified against the pinned HA API with in-memory registries.

### R15 — Incomplete metadata fields were over-interpreted

- **Root cause:** Missing attributes were treated as evidence of absence
  rather than unknown evidence.
- **Corrected source location:** `core/capabilities/metadata.py::_attribute_match`
  and `EffectMetadataStore::filter`.
- **Named regression test:**
  `tests/test_stage4nr.py::IndependentPolicyAndMetadataTests::test_scoped_and_incomplete_evidence`.
- **Actual result:** PASS. An entry with only moods and themes does not satisfy
  a color query; incomplete entries never become `verified`; negation returns
  no candidates.
- **Remaining limitation:** Absent attributes remain searchable as unknown
  evidence when no typed constraint is given, by design.

### R16 — Negated filtering could be inverted or ignored

- **Root cause:** Query tokens were matched positively even when the utterance
  excluded an attribute.
- **Corrected source location:** `core/capabilities/metadata.py::filter` negation
  guard; `core/capabilities/lighting.py::LightingHandler::resolve` negative-request
  handling.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_mixed_evidence_and_negation` and
  `IndependentPolicyAndMetadataTests::test_scoped_and_incomplete_evidence`.
- **Actual result:** PASS. “without pink”, “not pink” and “but not Rose Mist”
  produce clarification or no candidates, and no actionable token remains.
- **Remaining limitation:** Complex nested negation is not a full natural-language
  parser; it is deliberately refused rather than guessed.

### R17 — Multi-attribute filtering was not reliably ANDed

- **Root cause:** A candidate could satisfy only one of several requested
  attributes and still be ranked as a full match.
- **Corrected source location:** `core/capabilities/metadata.py::filter`
  requires all tokens to match before a candidate is created.
- **Named regression test:**
  `tests/test_effect_metadata.py::EffectMetadataStoreTests::test_multiple_attributes_are_anded_before_ranking`
  and `tests/test_stage4nr.py::IndependentPolicyAndMetadataTests::test_scoped_and_incomplete_evidence`.
- **Actual result:** PASS. `pink and blue` selects only the entry with both
  attributes; `slow pink and blue relaxing` selects only the synthetic entry
  satisfying all four constraints.
- **Remaining limitation:** Multi-attribute matching is deterministic token
  matching, not semantic entailment.

### R18 — Invocation and continuation were asserted beyond observable evidence

- **Root cause:** The real HA `ConversationInput` does not expose whether the
  call came from a pipeline, a direct conversation API call, or an agent-owned
  continuation.
- **Corrected source location:** `conversation.py::NibblerConversationEntity::async_process`
  sets `invocation="unknown"` and `agent_owned_continuation=False`; synthetic
  fixtures may set them explicitly.
- **Named regression test:**
  `tests/test_ha_api_compatibility.py::HARealApiCompatibilityTests::test_ha_invocation_and_speaker_evidence`.
- **Actual result:** PASS. Three real `ConversationInput` variants all reach the
  router with unknown invocation, no claimed continuation, and no service call.
- **Remaining limitation:** **Not verifiable in this stage.** Actual pipeline
  versus direct invocation, and whether HA or another agent really owns a
  continuation, cannot be established from the verified input fields. The
  adapter no longer claims modes it cannot observe.

### R19 — Agent registration, removal and config-entry lifecycle were unverified

- **Root cause:** The earlier tests covered schemas and runtime state but not
  the real dotted agent lookup, entity platform setup/unload, update listener,
  reload, failed-setup cleanup, or options unique-ID abort.
- **Corrected source location:** `__init__.py::async_setup_entry`,
  `async_unload_entry`, `async_reload_entry`; `conversation.py::async_setup_entry`;
  `config_flow.py::async_step_user`; `options_flow.py::NibblerOptionsFlow`.
- **Named regression tests:**
  `tests/test_ha_api_compatibility.py::HARealApiCompatibilityTests::test_entry_lifecycle_and_entity_agent_lookup`,
  `test_config_flow_unique_id_abort_and_create`,
  `test_options_flow_step_applies_edits`, and
  `test_real_flow_and_entity_base_classes`.
- **Actual result:** PASS. The pinned HA `async_get_agent` resolves the dotted
  entity ID after platform setup and returns `None` after unload; the update
  listener is registered, reload calls the entry ID, failed setup removes the
  runtime, unique-ID collision aborts, and options edits do not alter the
  authorization boundary.
- **Remaining limitation:** This uses real HA classes with an in-memory
  config-entry mock. No live HA config entry was created, reloaded or removed.

### R20 — Pending actions survived an observable intervening command

- **Root cause:** Clarification display history remained actionable after
  native-looking utterances in the same conversation.
- **Corrected source location:** `core/router.py::_handle_locked` native
  precedence and `_handle_unmatched`; `core/session.py::disarm`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_native_ordinal_command_disarms_choice`
  and `test_observed_session_isolation`.
- **Actual result:** PASS. A native-looking turn in the same conversation clears
  the token; a different conversation's ordinal remains usable; no service is
  called by the native turn.
- **Remaining limitation:** Invalidation is tied to observable text patterns
  in the synthetic router, not to a guaranteed HA pipeline event.

### R21 — Malformed script responses could be treated as success

- **Root cause:** Non-`ScriptResponse` or malformed data could reach the
  execution decision with an `ok` status.
- **Corrected source location:** `core/capabilities/lighting.py::LightingHandler::_call`
  response type/field check and `core/router.py::_execution_decision`.
- **Named regression test:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_bad_script_responses_are_not_success`.
- **Actual result:** PASS. `None`, `{}`, an unknown status and a response with
  non-dict data all refuse and leave `last_effect` unset.
- **Remaining limitation:** Real script return shapes were not changed or
  observed; the contract is enforced only in this code path.

### R22 — Model-assisted and deterministic actions used separate gates

- **Root cause:** The model follow-up path could bypass checks applied to
  deterministic execution.
- **Corrected source location:** `core/router.py::_execute_validated` is the
  single gate for deterministic and model-assisted action; it applies reservation,
  authorization, live capability and metadata checks before `execute`.
- **Named regression tests:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_model_cannot_establish_or_override_choice_intent`
  and `test_model_choice_rechecks_current_authority_and_capability`; HA
  `test_runtime_interlocks_and_histories`.
- **Actual result:** PASS. Revoking policy, provider, label or per-device model
  after the displayed list causes refusal even when the model reports high
  confidence; no service call occurs.
- **Remaining limitation:** The single validated path remains in-process only.
  The production adapter has no path to HA's service dispatcher.

### R23 — Histories and stores could grow without bound

- **Root cause:** Request history and session/outcome maps lacked hard capacity
  limits.
- **Corrected source location:** `core/session.py::SessionStore(capacity=256)`;
  `outcomes.py::OutcomeStore(capacity=256)`;
  `core/ollama_client.py::FakeOllamaClient(history_limit=0 in runtime)`.
- **Named regression tests:**
  `tests/test_stage4nr.py::ChoiceGateTests::test_hard_storage_limits` and HA
  `test_runtime_interlocks_and_histories`.
- **Actual result:** PASS. Session capacity is enforced by eviction, outcome
  capacity rejects new records, duplicates remain detected, and 40 runtime
  classification requests leave `recorded() == ()`.
- **Remaining limitation:** Capacity is per in-process instance. Persistence,
  multi-worker coordination and rate limiting are future work.

### R24 — Review A: edited known-target JSON was discarded

- **Root cause:** Normalizing a form submission could replace the edited
  `known_targets_json` with the normalized target dictionary from initial data.
- **Corrected source location:** `schemas.py::effective_settings` and
  `options_flow.py::NibblerOptionsFlow::async_step_init`.
- **Named regression tests:**
  `tests/test_integration_core.py::SettingsTests::test_options_known_targets_json_edits_are_applied`
  and HA `test_options_flow_step_applies_edits`.
- **Actual result:** PASS. Submitted JSON remains authoritative; the real HA
  options step emits normalized target data without changing the configured
  authorization source.
- **Remaining limitation:** End-to-end UI behavior in a live HA frontend was
  not exercised.

### R25 — Review A/B: acknowledgement and delivered-ID tables grew for the process lifetime

- **Root cause:** Dedupe tables were pruned only when records were touched.
- **Corrected source location:** `outcomes.py::OutcomeStore::_prune_locked`
  called from `record` and `snapshot`; hard `capacity` rejection in `record`.
- **Named regression tests:**
  `tests/test_integration_core.py::test_dedupe_state_is_pruned_with_records` and
  `tests/test_stage4nr.py::ChoiceGateTests::test_hard_storage_limits`.
- **Actual result:** PASS. Expired records, acknowledgements and delivered IDs
  are pruned; capacity is bounded; duplicate detection still works.
- **Remaining limitation:** TTL-window dedupe is not permanent replay
  protection, and no external producer can currently write records at all.

### R26 — Review A: hygiene file count was not repeatable

- **Root cause:** Generated bytecode and cache trees were included in the
  reported file count.
- **Corrected source location:** `scripts/check_hygiene.py::main` skips `.git`,
  `__pycache__` and `.pyc` files.
- **Named regression test:**
  `tests/test_harness_boundary.py::HarnessBoundaryTests::test_hygiene_ignores_generated_bytecode`.
- **Actual result:** PASS. A generated tree containing a forbidden-looking
  filename and a `.pyc` is ignored; the isolated report counts only the clean
  source file. The current worktree reports 111 files.
- **Remaining limitation:** The count is still a snapshot of the worktree, not
  a fixed project invariant.

### R27 — Review A: blank refusal reason was accepted

- **Root cause:** `reason` was globally optional, including for refusal
  outcomes.
- **Corrected source location:** `outcomes.py::_envelope_from_payload` requires
  a non-blank reason for `kind == "refusal"`; `service.py` still allows an
  optional reason for other outcome kinds.
- **Named regression test:**
  `tests/test_integration_core.py::test_refusal_requires_a_reason`.
- **Actual result:** PASS. Blank and whitespace refusal reasons are rejected;
  valid non-refusal envelope validation is unchanged.
- **Remaining limitation:** All public submissions are now rejected by the
  producer-trust interlock, so this contract check protects only trusted
  in-process callers.

### R28 — Review B: caller-supplied origin was trusted on outcome ingestion

- **Root cause:** Service permissions were treated as evidence of claimed
  user/device/satellite origin.
- **Corrected source location:** `service.py::async_record_outcome` rejects
  every caller; `runtime.py` retains only in-process `OutcomeStore` access.
- **Named regression test:**
  `tests/test_ha_api_compatibility.py::HARealApiCompatibilityTests::test_record_outcome_rejects_unverified_callers`.
- **Actual result:** PASS. Named and contextless callers alike are rejected and
  no record is stored.
- **Remaining limitation:** No attested external producer exists. This is a
  fail-closed boundary, not proof of producer identity.

### R29 — Review B: generated bytecode was present in the worktree

- **Root cause:** Test runs generated `__pycache__` and `.pyc` files that were
  not part of the source inventory.
- **Corrected source location:** `scripts/check_hygiene.py` ignores generated
  artifacts; the sanitized review ZIP excluded them; no implementation depends
  on them.
- **Named regression test:**
  `tests/test_harness_boundary.py::HarnessBoundaryTests::test_hygiene_ignores_generated_bytecode`.
- **Actual result:** PASS. Generated artifacts are ignored by hygiene and
  compilation checks run clean.
- **Remaining limitation:** Worktree caches were not deleted; this stage does
  not clean the checkout or change `.gitignore` beyond the existing exclusions.

### R30 — Review B: config/options flow and lifecycle coverage was incomplete

- **Root cause:** Earlier evidence checked schemas and runtime state but not
  real flow steps, unique-ID abort, platform setup/unload or failed setup.
- **Corrected source location:** `config_flow.py`, `options_flow.py`, `__init__.py`
  and `conversation.py` as named in R19; `tests/test_ha_api_compatibility.py`
  exercises the pinned HA contracts.
- **Named regression tests:**
  `test_config_flow_unique_id_abort_and_create`,
  `test_options_flow_step_applies_edits`,
  `test_entry_lifecycle_and_entity_agent_lookup`, and
  `test_async_setup_registers_action_once`.
- **Actual result:** PASS. Real HA flow result types, abort reason, options
  normalization, one-time service registration, entity lookup/removal and
  failed-setup cleanup are verified with in-memory adapters.
- **Remaining limitation:** A full HA test harness and live config-entry UI
  were not available; these are API-contract checks, not a live install.

## Explicitly unverifiable behavior

The following remain documented boundaries rather than claimed corrections:

- Actual native delegation before the agent, and actual invocation source, are
  not fields on the verified HA `ConversationInput`; the adapter reports
  `invocation="unknown"` and `agent_owned_continuation=False`.
- Actual continuation ownership by HA or another agent cannot be observed from
  this integration. Synthetic fixtures model those modes explicitly and prove
  routing rules, not live ownership.
- Speaker identity on shared hardware cannot be derived from the client account,
  device ID or satellite ID. Hardware IDs remain origin metadata only.
- No independently attested external outcome producer is installed. Public
  outcome ingestion is rejected; trusted in-process access remains.
- No live script-policy or label verifier is installed. Configured authorization
  cannot by itself enable execution.
- Real Ollama behavior, latency and token use were not measured; all inference
  is scripted mock JSON.
- Production effect metadata was not collected; synthetic metadata carries no
  household values.
- No live device action, pipeline change, config-entry creation, Core restart or
  upgrade was made.

## Deployment state

- The installed Stage 4J pilot and its four scripts remain the rollback path
  and were not touched.
- Version `0.0.0.dev0` remains pre-alpha; `v0.1.0` stays reserved.
- Changes are local and uncommitted/unpushed in
  `stage4n/integration-foundation`. No merge, tag or publication was performed.
- Any future installable stage needs separate approval, a real HA validation
  environment, live policy/producer evidence and a controlled apply phase.
