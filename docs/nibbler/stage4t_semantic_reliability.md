# Stage 4T — semantic reliability evidence review and narrow candidate selection

Status: branch-only on `stage4s/inference-contract-performance`. No merge, PR,
tag, release, deployment, production configuration change, Home Assistant
restart, device action, model download/create/delete/modify, or production
Assist model change was made.

Checkpoint `25e11a2` was accepted by the owner. Its full HA runtime, container
startup smoke and `validate` workflows all completed successfully. A fresh
budget of up to **120 sequential inference requests**, 60 s per request and
1800 active seconds was authorized for the focused evaluation below, superseding
the unused Stage 4S remainder. Temporary model switching during a quiet period
was approved; persistent Ollama configuration and production Assist model
selection remain unchanged.

## Evidence reviewed before inference

The review used only existing Stage 4S artifacts:

- `docs/nibbler/evidence/stage4s-multimodel-quiet-period.json` — per-request
  screen, held-out and prefix-labelled attempts for six non-resident models.
- `docs/nibbler/evidence/stage4s-qwen3-8b-heldout-corrected.json` and
  `stage4s-qwen3-8b-diagnostics-corrected.json` — corrected resident evidence.
- `docs/nibbler/evidence/stage4s-model-inventory.json` — exact installed tags.
- `harness/benchmark.py` and `scripts/stage4s_benchmark.py` — unchanged
  expectations, scoring code and runner instrumentation.
- `custom_components/nibbler/core/semantic.py` and `router.py` — contract and
  deterministic pre-inference routes.

All examples below are synthetic prompts from the harness. No real entity ID,
room, label, script or household wording appears in them.

## Failure classification

| Category | Synthetic prompt | Expected decision | Observed failure | Classification |
|---|---|---|---|---|
| Incorrect semantic equivalence | “Give the room a woodland feel.” | `apply`, `Forest`, `inferred` | `qwen3:4b-instruct` proposed `Aurora`; `lfm2.5:8b` proposed target `First Light` and value `Aurora`. | Model selected a lexically nearby but unsupported candidate. Validator correctly accepted the schema; semantics were wrong. |
| Unsupported request mapped to a candidate | “Give the room a sunset feel.” / “Set the lights to Sunset.” | `clarify`, owner `none`, no value | Several models, including `qwen3:8b`, proposed `apply` + `Aurora` with high confidence. | Unsupported wording was forced into an available value. This is the dominant cross-model weakness. |
| Genuine ambiguity resolved incorrectly | “Give the room something calm.” / “Make the room feel calm.” | `clarify`, owner `none` | `qwen3:4b-instruct` and `lfm2.5:8b` chose `Aurora`; resident `qwen3:8b` chose `Forest`. | Ambiguity was treated as an actionable value instead of requesting clarification. |
| Incorrect target selection | “Give the Second Light a woodland feel.” | target `Second Light`, value `Forest` | `qwen3:4b-instruct` and `lfm2.5:8b` chose `First Light`; xLAM chose the right target but value `Aurora`. | Target/capability selection can fail independently of schema validity. Capability was `lighting` in the observed actionable proposals, but the current scorer does not check it. |
| Schema/contract incompatibility | Various routed requests | Valid, closed proposal or an explicit `clarify` | Granite, Home-Llama and xLAM emitted `apply` with `value:null`; Home-FunctionGemma emitted out-of-range confidence and extra fields on `refuse`/`discover`; earlier `qwen3:8b` emitted `refuse` with capability/value set. | Validator rejection is correct. These are contract failures, not valid no-match decisions. |
| Benchmark expectation or scoring issue | Corrected held-out cases | As currently encoded | Earlier files expected `inferred` for the verbatim label “aurora”, expected `clarify` for a listed `Borealis` value, and scored native/refusal cases as inference-required. | Already corrected in the current harness. No expectation was weakened for Stage 4T. Remaining caveats are denominator/fidelity notes, not model failures. |

### Why 100% structured validity meant 0% semantic accuracy

For all eight routed requests, `qwen3:4b-instruct` returned the same proposal:
`apply`, capability index `0`, target index `0` (`here`), value index `1`
(`Aurora`), confidence `0.98`. `lfm2.5:8b` returned the same shape with target
index `1` (`First Light`), value index `1` and confidence `0.85`, except one
request where confidence was `0.0`.

Those payloads satisfy the closed schema, so routed structured validity was
8/8, but the models never emitted `clarify`, `refuse` or the correct target and
value. The reported overall “100% validity / 60% accuracy” includes 12
deterministic pseudo-records auto-marked valid and passed with zero inference;
the meaningful routed result is 0/8 accuracy with 8/8 parseable proposals. This
is mode collapse, not a schema defect, and it must not be addressed by relaxing
validation.

### Granite and Home-Llama `value:null`

Those rejections were **not** semantically appropriate no-match decisions. The
contract requires a supplied value index for `apply`. A supported no-match is
`clarify` with no capability, target or value. Emitting `apply` + `value:null`
is an incomplete actionable proposal, so `ContractError("semantic value index
was not supplied as a candidate")` is the correct fail-closed result.
Home-Llama would additionally fail the runtime confidence gate. No validator
rule was loosened.

### Scoring caveats retained, not changed

- Deterministic routes are auto-marked valid/passed, so overall and routed
  denominators differ. Reports should state both.
- The benchmark calls the payload validator directly and bypasses the engine's
  `min_confidence` gate and the handler's proposal resolution. Low-confidence
  payloads can be scored structurally valid even when runtime would reject them.
- `_interpretation_checks` does not compare `expected.capability`; ownership is
  derived from intent rather than independently observed.
- `capability` on `clarify`/`refuse` expectations is descriptive only and is not
  scored.

## Narrow candidate-selection contract

A non-production, evaluation-only path was added for turns where deterministic
processing has already established action, target and capability. The model
resolves only the remaining value uncertainty:

- Input is the original synthetic wording plus the exact supplied value labels.
  It contains no entity IDs, target IDs, capability list or execution authority.
- Output is exactly two fields: `decision` and `candidate`, with a closed schema
  and `additionalProperties: false`.
- `decision` is one of `equivalent`, `no_match` or `ambiguous`. A candidate index
  is required only for `equivalent`, and `no_match`/`ambiguous` must not select a
  value.
- The validator checks the index against the exact supplied list, rejects extra
  or missing fields, and derives `exact` versus `inferred` from the same
  exact-value precedence used by the broader contract.
- `SemanticInferenceEngine.propose_candidate()` uses exactly one inference call;
  unavailable or invalid output fails closed with an error, never an action.
- The broader schema v2 path remains unchanged for requests that need full
  interpretation. Exact and native routes still use zero inference; failed or
  ambiguous proposals still clarify/refuse without a second call.
- No production router wiring, household synonym, scenario-specific mapping or
  authorization change was made.

The runner gained a `candidate` phase with eight eligible synthetic scenarios:
two semantic-equivalent, two explicit-target, two unsupported and two ambiguous
cases. Scenarios depending on exact-value precedence, discovery, native,
unrelated or refusal handling remain on the deterministic/broader path so their
expectations are not altered.

## CI, checkpoint and ownership follow-up

- Final Stage 4S CI: `cc9081e` `validate` check run `141435394582` in Actions run
  `46291334677` completed with `success`. The legacy commit-status endpoint
  stayed `pending` because Actions publishes Check Runs, not commit statuses.
- Stage 4T code CI for `b22b742`: `validate` check run `141439740000` in Actions
  run `46292720656`, `Real HA runtime on GitHub-hosted runner` check run
  `141439740384` and `HA container import/startup smoke` check run
  `141439740057` in Actions run `46292720639` all completed with `success`.
- `.github/workflows/stage4o-runtime-validation.yml` now also triggers on
  `stage4*/**` pushes, so Stage 4S and subsequent development branches run both
  `Real HA runtime on GitHub-hosted runner` and `HA container import/startup
  smoke`. Job names, pinned versions, `contents: read` permissions and the
  absence of deploy/release triggers were preserved.
- The accepted Stage 4R reference is `62a64f4c030e647662faa98229051fcad866a268`.
  The later `8873076ff1c5f503a7055d76b17fb54973284c8a` was an early Stage 4S
  commit accidentally pushed while `stage4r/response-policy-ownership` was
  checked out. It is documented additively; no rewrite, reset, force-push or tag
  was used.
- Native ownership remains unresolved in production. The installed adapter
  always reports `invocation="unknown"` and
  `agent_owned_continuation=False`; HA decides real continuation. Delegation is
  a decision marker, not an execution hand-off. There is no observed loop/turn
  budget, and a locally satisfied native-first intent can leave prior pending
  context armed until a later direct turn reaches Nibbler. Existing portable
  tests cover synthetic ownership bits, one inference call, native routes with
  no script calls, and fail-closed authorization; real ownership and stale
  pending context still need owner-only validation.
- Source review of HA 2026.11.3 clarified why the adapter cannot do better:
  `ConversationInput` exposes only text, context, IDs, language, agent ID and
  optional extra prompt. It has no invocation-source or ownership field. The
  Assist pipeline tracks the owning agent in `PipelineConversationData` and, on
  the following turn, clears it before the agent is called and sets
  `_intent_agent_only=True`, skipping sentence triggers and local intents. An
  explicitly configured agent-owned pipeline therefore prevents native commands
  from terminating before Nibbler, but the selected agent cannot tell that Core
  owns the turn and must not condition native delegation on an unobservable
  flag. A disposable-HA objective was added to verify the routing, disarming and
  zero-execution behavior without touching production.
- The restricted initial deployment therefore keeps complete explicit commands
  on the native pipeline, lets Nibbler answer discovery/clarification/refusal
  turns with no execution, and does not enable actionable contextual follow-ups
  or native delegation. All existing execution interlocks stay in force. This
  avoids blocking a useful controlled pilot on an ownership signal that Core
  2026.11.3 does not expose.
- The Assist pipeline selects the `Nibbler AI` conversation engine with local
  STT/TTS. The Ollama integration lists four conversation subentries, but the
  allowed read-only HAB commands expose titles, not subentry model/context
  options. Current `qwen3:8b` residency is not proof of the configured model;
  the exact production subentry model remains unconfirmed without starting a
  reconfigure flow or using restricted internal state, neither of which was
  done.

## Focused evaluation design

The owner superseded the unused Stage 4S remainder with a fresh budget of up to
120 sequential requests. The harness was extended with three phases whose job
counts sum to exactly 120:

| Phase | Workloads | Contract(s) | Requests |
|---|---|---|---|
| `stage4t_diagnostics` | Existing eight eligible diagnostic scenarios | `refined` + `candidate` | 48 |
| `stage4t_unseen` | New separate ten-scenario synthetic set | `refined` + `candidate` | 60 |
| `stage4t_controls` | Four order/wording controls | `candidate` only | 12 |

The unseen set is distinct from the unchanged held-out set in
`harness.benchmark`: three semantic-equivalence, three unsupported, one
unsupported-catalog and three ambiguous cases, using unfamiliar labels
(`Borealis`, `Ember`) and reversed candidate order. Controls hold text and
expected decision fixed while reversing candidate order, so order dependence is
measured directly. No original expectation was modified. Every candidate job
records deterministic eligibility (action established, target `here`, real
capability, no retry) before the single inference call.

Reports keep deterministic zero-inference results separate and break routed
results into structured validity, correct equivalent/no-match/ambiguity
decisions, incorrect confident matches, unnecessary clarification, wrong
equivalent values, overall routed accuracy and maximum inference calls.
Telemetry keeps prompt/completion tokens, generation duration, first-token
latency, validated-proposal latency, cold/warm wall latency, residency and
context size.

Isolation remains mandatory: synthetic catalogs and requests only, sequential
requests, no HA service calls, no tool execution, no persistent semantic cache,
no model download/create/delete/modify and no persistent Ollama configuration
change. Original residency and keep-alive behavior are restored where practical.

## Verification evidence

- Offline suite: **159 tests OK (16 skipped)**.
- `python3 -m harness.benchmark`: **8/8**, prompt max 1127 chars.
- `python3 -m harness.replay`: **25/25 fixtures passed**.
- `python3 scripts/check_hygiene.py`: **143 files checked**.
- `git diff --check`: clean.
- CI workflow YAML validated with the authenticated Home Assistant YAML language
  server (HA 2026.11.3), zero diagnostics.
