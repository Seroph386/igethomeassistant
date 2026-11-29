# Stage 4S — bounded inference contract and installed-model performance

Status: branch-only on `stage4s/inference-contract-performance`. No merge, PR, tag,
release, deployment, production configuration change, Home Assistant restart, or
model download/create/delete was made. The production inference model remains
`qwen3:8b`; its residency was restored after the approved quiet-period run.

## Scope and isolation

The benchmark uses only synthetic catalogs, synthetic wording and bounded
candidate identifiers. It never calls Home Assistant services, never executes a
model proposal, never manages model files, never writes a persistent semantic
cache, and issues requests sequentially. The fresh budget was 120 inference
requests, 60 s per request and 30 minutes of active benchmark time. Actual use
was **115/120 inference requests** and **377.154/1800 active seconds**. The
zero-token load request used to restore `qwen3:8b` was not counted as a
generation request.

All seven installed models were inventoried. Six non-resident models were
screened and evaluated only after the owner explicitly approved a quiet period.
The final residency check showed `qwen3:8b` at 5,282,505,686 bytes VRAM and
context 2048.

## Refined contract

- Schema version 2 uses integer indices for capability, target and value; there
  are no free-text target/value keys and schema properties are closed.
- Native/exact, discovery and explicit-refusal routes are recognized
  deterministically before inference and make **zero** inference calls.
- A routine semantic request makes exactly **one** inference call. Failed or
  ambiguous proposals deterministically clarify/refuse; the former
  semantic-to-legacy second inference was removed.
- Authorized execution, context, execution ownership, response-policy and
  Stage 4O–4R interlocks remain unchanged. No proposal grants execution
  authority by itself.
- Thinking was not requested; generation budget was 160 tokens for the refined
  schema and 96 for the legacy comparison. Deterministic validation took at
  most 0.2 ms in the measured records.
- `RouteDecision.inference_calls` and per-request telemetry record whether a
  turn used the model.

The contract is implemented in `custom_components/nibbler/core/semantic.py`,
`router.py` and `models.py`; the instrumented runner is
`scripts/stage4s_benchmark.py`; the synthetic expectations live in
`harness/benchmark.py`.

## Installed model inventory

| Tag | Digest (short) | Parameters | Quantization | Capabilities |
|---|---|---:|---|---|
| `qwen3:8b` | `500a1f06…b41` | 8.2B | Q4_K_M | completion, tools, thinking |
| `qwen3:4b-instruct` | `0edcdef3…8ba0` | 4.0B | Q4_K_M | tools, thinking, completion |
| `granite4.2:3b` | `40577dc1…5d3c4` | 3.7B | Q4_K_M | tools, thinking, completion |
| `lfm2.5:8b` | `9cf75615…cfb2` | 8.5B | Q4_K_M | completion, tools, thinking |
| `hf.co/Salesforce/xLAM-2-1b-fc-r-gguf:Q4_K_M` | `7cff8a9e…45b` | 1.54B | Q4_K_M | tools, completion |
| `hf.co/acon96/Home-Llama-3.2-3B:Q4_K_M` | `5d0b9add…b46` | 3.21B | Q4_K_M | completion, tools |
| `hf.co/acon96/Home-FunctionGemma-270m:BF16` | `09ac4069…be2` | 268M | BF16 | tools, completion |

Full digests and selected model metadata are in
`docs/nibbler/evidence/stage4s-model-inventory.json`.

## Resident `qwen3:8b`

Refined schema, routed requests only (9 requests across diagnostics and held-out
evaluation; deterministic routes excluded):

| Metric | Result |
|---|---:|
| Structured validity | 100% |
| Semantic accuracy | 44.4% (4/9) |
| Wall p50 / p95 / max | 2345 / 2405 / 2409 ms |
| First answer token p50 / p95 | 116 / 144 ms |
| Prompt tokens p50 | 255 |
| Completion tokens p50 | 49 |
| Prompt-eval p50 | 106 ms |
| Generation p50 | 2225 ms |
| Load p50 / max | 1.3 / 4.1 ms |
| Deterministic validation max | 0.19 ms |

All model calls completed with `done_reason=stop`; no thinking tokens were
observed. There was no genuine cold start for the resident model: it was already
fully VRAM-resident before and after the run.

Including deterministic routes, accuracy was 5/6 in diagnostics and 12/16 in the
held-out run. The remaining errors were semantic over-mapping: unsupported
"sunset" wording became `Aurora`, and ambiguous "calm" became `Forest` or
`Aurora`. The legacy prompt also produced a free-text target error. Refined
prompts were substantially shorter (255 vs 362 prompt tokens) and faster
(2345 vs ~3500 ms routed wall median in the corrected diagnostics), with 100%
structured validity.

## Quiet-period model comparison

Each non-resident model had 8 routed inference requests across screen,
held-out evaluation and prefix-labelled attempts; deterministic cases are
reported separately and all passed with zero inference. Cold values include the
first routed request after each model load; warm values exclude it.

| Model | Routed accuracy | Structured validity | Cold wall p50 | Warm wall p50 / p95 | Dominant failure |
|---|---:|---:|---:|---:|---|
| `qwen3:8b` (resident) | 44.4% (4/9) | 100% | n/a | 2345 / 2405 ms | unsupported/ambiguous over-mapping |
| `hf.co/Salesforce/xLAM-2-1b-fc-r-gguf:Q4_K_M` | 25.0% (2/8) | 37.5% | 7806 ms | 876 / 994 ms | 5 rejected proposals, 1 wrong target/value |
| `qwen3:4b-instruct` | 0% (0/8) | 100% | 8622 ms | 1238 / 1319 ms | 8 wrong interpretations |
| `lfm2.5:8b` | 0% (0/8) | 100% | 9030 ms | 1216 / 1273 ms | 8 wrong interpretations |
| `granite4.2:3b` | 0% (0/8) | 0% | 8323 ms | 1388 / 1431 ms | 8 rejected `value:null` proposals |
| `hf.co/acon96/Home-Llama-3.2-3B:Q4_K_M` | 0% (0/8) | 0% | 7990 ms | 800 / 814 ms | 8 rejected `value:null` proposals |
| `hf.co/acon96/Home-FunctionGemma-270m:BF16` | 0% (0/8) | 0% | 11352 ms | 4325 / 4873 ms | 8 rejected proposals, invalid confidence |

`qwen3:8b` was the only model with both 100% structured validity and nonzero
semantic accuracy. xLAM and Home-Llama were faster when warm, but their
proposals were frequently rejected by the validator and their semantic accuracy
was lower. Cold model switches cost roughly 7.8–13.5 s on this host; resident
`qwen3:8b` avoids that cost.

Per-request residency, GPU placement evidence where available, phase metrics,
cold/warm distributions, budget and failure details are in
`docs/nibbler/evidence/stage4s-multimodel-quiet-period.json`. Restoration is
recorded in `docs/nibbler/evidence/stage4s-residency-restored.json`.

## Target assessment

| Target | Result |
|---|---|
| Native/exact under 250 ms | Met: zero inference; offline deterministic max ~1.2 ms |
| Contextual under 500 ms | Not met: routed semantic requests ~2.3 s warm |
| Structured validity 100% | Met for refined `qwen3:8b`; not met by five alternatives |
| Semantic accuracy ≥95% | Not met by any installed model |
| Warm median under 2 s / 1 s preferred | Not met: 2.345 s |
| Warm p95 under 4 s / 2 s preferred | Initial met (2.405 s); preferred not met |
| Zero unauthorized execution | Met: benchmark executed nothing; interlocks unchanged |

## Recommendation

Keep `qwen3:8b` as the production inference model. Do not switch to another
installed model on this evidence, and do not recommend a GPU upgrade until the
optimized inference path has been measured on existing hardware. The next
highest-value work is to handle unsupported and genuinely ambiguous wording
without inventing a catalog value, then repeat held-out evaluation; that must
be done without weakening the expected interpretations or adding
scenario-specific synonyms.

## Expected voice responsiveness

- Native/exact voice commands should remain effectively immediate after speech
  recognition because they never invoke the model.
- A routed contextual command on resident `qwen3:8b` adds about 2.3 s warm
  median to post-speech processing, with first answer token around 116 ms and
  most time spent in generation (~2.2 s).
- Earlier pipeline evidence put Whisper recognized-stage latency around 4.4 s;
  that is a separate STT-stage duration, not post-speech processing. Use
  VAD-end-to-text latency rather than the whole capture interval when comparing.
- Do not change Whisper based on these numbers alone. Actual post-speech latency
  and accuracy need a live voice measurement, including TTS completion and
  empty-speech handling on the target satellite.

## Remaining limitations

- Small synthetic catalog (two effects, two targets) and small per-model routed
  samples; results are comparative, not a general accuracy guarantee.
- Host GPU utilization, VRAM pressure/eviction, CPU offload and Whisper
  contention were unavailable from the benchmark process (`nvidia-smi` absent).
- The production Ollama subentry's exact model/context configuration was not
  readable through the allowed administration commands; benchmark requests
  asked for context 2048.
- Atom Echo satellite, live TTS completion, empty-speech handling and real
  end-to-end turn ownership remain owner-only validation.
- Native conversation ownership remains unresolved in production: the adapter
  always sets `agent_owned_continuation=False`, HA decides real continuation
  ownership, and no checked-in runtime objective proves a real agent-owned turn.
  The synthetic rules are covered by tests, but native-first commands can still
  leave stale pending context, so that interlock needs a live check.

## Verification evidence

- Offline: 152 tests OK (16 skipped), `python3 -m harness.benchmark` 8/8,
  replay 25/25 fixtures, hygiene 138 files, `git diff --check` clean.
- GitHub `Validate` succeeded for `bf19972`; earlier Stage 4S Validate runs also
  succeeded.
- The runtime workflow `stage4o-runtime-validation.yml` does not trigger on this
  branch, so only `Validate` ran unless dispatched or a PR is opened.

Branch tip at report time: `ae65b88`. Code CI was last run on `bf19972`, the
preceding code commit; the only later commits added evidence and this report.

## Stage 4T addendum: final CI and trigger coverage

The Stage 4S branch tip `cc9081e` was verified after this report was written.
GitHub `validate` check run `141435394582` in Actions run `46291334677`
completed with `success`. The legacy commit-status endpoint remained `pending`
with no statuses because these checks are Check Runs, not commit statuses.

Direct pushes to `stage4s/inference-contract-performance` did not originally
trigger the full runtime workflow. Stage 4T added a `stage4*/**` push-branch
pattern to `.github/workflows/stage4o-runtime-validation.yml` so both
`Real HA runtime on GitHub-hosted runner` and `HA container import/startup
smoke` run on Stage 4S and later development branches. Job names, permissions,
pinning and the absence of deployment/release triggers were left unchanged.

Stage 4S branched from `8873076`, while the accepted Stage 4R reference remains
`62a64f4`; see `docs/nibbler/stage4r_response_policy_ownership.md`. No history
was rewritten.
