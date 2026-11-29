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
  STT/TTS. A read-only HAB audit confirmed the Ollama entry (four subentries,
  both `conversation` and `ai_task_data` subentry types supported). `hab
  integration subentry list` exposes only titles — `Nibbler AI`, `Nibbler 8B`,
  `Nibbler Granite`, `Nibbler Liquid` — and no model or context option. `hab
  integration get` likewise returns entry metadata only. Reading the exact
  model would require `integration subentry flow start`, a write that creates a
  pending flow, or restricted internal state; neither was done. Current
  `qwen3:8b` residency is not proof of the configured model, and a title is not
  a configuration value. The exact production subentry model remains
  unconfirmed.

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

## Focused evaluation result

The authorized run used **120/120 sequential requests** in 169.8 s with no
timeouts, provider errors, skipped jobs, HA calls, tool execution, model
management, persistent cache writes or synthetic-catalog escapes. Ollama
0.40.18 served every request with `num_ctx=2048`, JSON-schema output and
thinking disabled. `host_gpu_probe` was unavailable (`nvidia-smi` absent), so
VRAM pressure and CPU offload were not measured.

| Model | Contract | n | Strict structured validity | Passed / accuracy | Warm wall p50 / p95 | Cold wall range |
|---|---|---:|---:|---:|---:|---:|
| `qwen3:8b` | refined v2 | 18 | 18/18 (100%) | 5 (27.8%) | 2400 / 2513 ms | 7300–9469 ms |
| `qwen3:8b` | candidate | 22 | 6/22 (27.3%) | 3 (13.6%) | 551 / 810 ms | 7986 ms |
| `qwen3:4b-instruct` | refined v2 | 18 | 17/18 (94.4%) | 2 (11.1%) | 1320 / 1377 ms | 8627–8870 ms |
| `qwen3:4b-instruct` | candidate | 22 | 0/22 (0%) | 0 (0%) | 329 / 466 ms | 7712 ms |
| xLAM-2-1b Q4_K_M | refined v2 | 18 | 5/18 (27.8%) | 2 (11.1%) | 962 / 1075 ms | 7538–7770 ms |
| xLAM-2-1b Q4_K_M | candidate | 22 | 22/22 (100%) | 8 (36.4%) | 277 / 365 ms | 7182 ms |

Across contracts: refined 9/54 passed (16.7%), candidate 11/66 passed
(16.7%); strict validity 40/54 (74.1%) and 28/66 (42.4%). No phase or model
combination approached the 95% semantic-accuracy target. `handling`
(no-match/ambiguity/clarify) accuracy was **0/36** on the refined path and
**0/42** on the candidate path; the broader schema effectively collapsed to
`apply` on 40/54 routed requests.
Decision-level accuracy on the candidate path was 0.464 (66 cases). Maximum
inference calls was **1** in every routed case. The focused phases contain
**zero deterministic zero-inference jobs by design** (`inference_free_count=0`);
deterministic routes were not rerun here and remain covered by the unchanged
unit/replay suites.

Decision-level breakdown (coarse for refined v2: `apply`→equivalent, any
non-apply→no_match, so it cannot claim correct ambiguity decisions):

| Contract / model | Correct equivalent | Correct no-match | Correct ambiguous | Incorrect confident match | Wrong equivalent value | Passed |
|---|---:|---:|---:|---:|---:|---:|
| refined, all | 16 | 0 | 0 | 24 | 16 | 9 |
| candidate, all | 11 | 2 | 0 | 13 | 2 | 11 |
| candidate, qwen3:8b | 3 | 0 | 0 | 3 | 0 | 3 |
| candidate, qwen3:4b-instruct | 0 | 0 | 0 | 0 | 0 | 0 |
| candidate, xLAM-2-1b | 8 | 2 | 0 | 10 | 2 | 8 |

No model produced all three candidate decisions: `qwen3:8b` emitted only
`equivalent`/`no_match` (16 of 22 were `no_match`), `qwen3:4b-instruct` emitted
only `ambiguous`/`no_match` (12 of 22 were `ambiguous`, so it never proposed an
action), and xLAM emitted only `equivalent`/`no_match` (18 of 22 were
`equivalent`, including ten incorrect confident matches). Unnecessary
clarification was zero in both contracts, but that is a consequence of the
decision collapse, not evidence of correct ambiguity handling.

Order and wording controls failed independently of pace:

- qwen3:8b: identical text with reversed candidate order changed
  `unsupported_proposal` to a correct `equivalent` proposal.
- xLAM: the no-match control returned valid but wrong `equivalent` proposals in
  both orders, selecting `Forest` forward and `Aurora` reversed — the value
  changed with candidate order.
- qwen3:4b-instruct: both order controls were contract-invalid.

The separate unseen set (unfamiliar labels `Borealis`/`Ember`, 10 scenarios)
did not rescue any model: refined 5/30 and candidate 6/30 passed, while the
original diagnostics set scored refined 4/24 and candidate 2/24. The controls
were 3/12 passed. These results are not
explained by cache effects: repeated-prefix attempts are labelled only, and
Ollama exposes no prefix-cache-hit field here.

A **sensitivity check only** — not a contract change — shows that all 38 strict
candidate validation failures came from one rule: a non-`equivalent` decision
that still carried the harmless index `0`. Ignoring that redundant index would
raise candidate structured validity to 66/66, but decision accuracy would still
be 11/22 for each Qwen model and 10/22 for xLAM. The two-field output
**does meaningfully improve speed and compactness** (candidate prompt 135–147
tokens vs 246–258 for refined; completion 10–14 vs 30–52; warm wall p50
277–551 ms vs 962–2400 ms), but it does **not** improve strict validity on its
own (42.4% candidate vs 74.1% refined) and does **not** make semantic decisions
reliable enough to generalize.

Telemetry is retained in `docs/nibbler/evidence/stage4t-candidate-evaluation.json`
per request: prompt/completion tokens, prompt/eval/generation durations,
first-token latency (warm p50 61–126 ms; cold p50 7.0–7.6 s), validated-proposal
latency (candidate p50 335 ms across all jobs; refined p50 1333 ms), cold load
duration (6.4–7.3 s), residency and context size. The initial `/api/ps` was
empty; the benchmark left xLAM resident, and that residency was explicitly
unloaded with `keep_alive: 0` afterwards. `/api/ps` is empty again, matching
the starting state. No persistent Ollama setting or production Assist model
was changed.

## Verdict

The narrow candidate-selection contract remains **experimental only**. Do not
generalize it into the production router: it misses the 95% accuracy target by
a wide margin, cannot express ambiguity reliably, and shows order dependence.
Keep broader schema v2 for full interpretation, keep exact/native/discovery/
refusal routes deterministic and zero-inference, keep one inference call
maximum, keep independent authorization and live validation, and keep the
failed-proposal clarification/refuse behavior. Do not add household synonyms,
scenario-specific mappings, weakened validation or relaxed expectations to
manufacture a pass. The current `qwen3:8b` production model choice is unchanged.

Restricted initial pilot mode remains the owner-gated path: complete explicit
commands on the native pipeline, Nibbler responses limited to
discovery/clarification/refusal with no execution, actionable contextual
follow-ups and native delegation disabled, and all interlocks plus live
authorization preserved. Objective 15 passed in the disposable HA instance: an
agent-owned turn skipped local intents, reached Nibbler, executed nothing and
disarmed stale pending context. That validates Core 2026.11.3 pipeline routing,
not production ownership, which the adapter still cannot observe.

## Verification evidence

- Offline suite: **164 tests OK (16 skipped)**.
- `python3 -m harness.benchmark`: **8/8**, prompt max 1127 chars.
- `python3 -m harness.replay`: **25/25 fixtures passed**.
- `python3 scripts/check_hygiene.py`: **144 files checked**.
- `git diff --check`: clean.
- CI workflow YAML validated with the authenticated Home Assistant YAML language
  server (HA 2026.11.3), zero diagnostics.
- `e03bc33` CI: `HA container import/startup smoke`, `validate` and `Real HA
  runtime on GitHub-hosted runner` all completed with `success`. The runtime
  validator returns its failed-check count as its exit code, so this confirms
  objective 15 passed.
- `360bd99` CI was pushed before the agent-owned-routing doc/test change; its
  check evidence is retained in the commit history.
