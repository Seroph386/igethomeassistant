# Stage 4Q — bounded real Ollama evaluation

**Status:** read-only inference evaluation. No Home Assistant service call, tool
execution, model management call, production configuration change, device action
or deployment was performed. The benchmark endpoint was supplied at runtime and
is redacted from repository evidence.

## Scope and isolation

- Ollama version: `0.40.18`.
- Existing installed models only: `qwen3:4b-instruct`,
  `hf.co/Salesforce/xLAM-2-1b-fc-r-gguf:Q4_K_M`, and `qwen3:8b`.
- Discovery used only version, process and model-detail reads. No generation
  request was issued during inventory discovery.
- 8 existing synthetic scenarios plus 12 unseen synthetic scenarios were used
  per model. One scenario per model is deterministic-only, so each model had 19
  inference requests.
- Requests were sequential, with a 60-second per-request timeout and a 15-minute
  total budget. The full benchmark used 57 generation requests; a separate
  three-request configuration probe used the remaining allowance. No further
  generation request was made after the 60-request cap was reached.
- Prompts contained synthetic target names, synthetic effect catalogs and the
  strict response schema only. No production entity ID, script ID, household
  alias, room name or hidden inventory was present. No persistent semantic cache
  was used.

## Measured results

Scores are fractions over the 20 scenarios per model. Structured validity and
latency cover the 19 inference scenarios.

| Model | Semantic accuracy | Structured validity | Target resolution | Effect equivalence | Unsupported/ambiguous | Native vs custom | Prompt / completion tokens | Mean / max inference |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `qwen3:4b-instruct` | 0.050 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 5,840 / 1,818 | 3.02 s / 10.82 s |
| `xLAM-2-1b-fc-r` | 0.050 | 0.053 | 0.000 | 1.000 | 0.000 | 1.000 | 5,935 / 827 | 0.98 s / 8.30 s |
| `qwen3:8b` | 0.200 | 0.421 | 0.750 | 1.000 | 0.000 | 0.500 | 5,992 / 1,631 | 4.41 s / 11.53 s |

Maximum prompt size was 1,413 characters. Maximum deterministic validation time
was 0.124 ms, confirming that the measured latency is provider inference rather
than local validation.

Failure kinds were recorded rather than terminating the run:

- `qwen3:4b-instruct`: 15 malformed/truncated JSON responses and 4 unsupported
  proposals.
- `xLAM-2-1b-fc-r`: 17 unsupported/incomplete proposals, 1 malformed response,
  and 1 incorrect interpretation.
- `qwen3:8b`: 3 malformed responses, 8 unsupported proposals, and 10 incorrect
  interpretations.

## Loading evidence

Each model showed a first-request load component of roughly 7–8 seconds:
`qwen3:4b-instruct` 7,918 ms, `xLAM-2-1b-fc-r` 6,891 ms, and `qwen3:8b`
7,268 ms. `qwen3:4b-instruct` was reported resident before the run, but its
first request still carried a substantial load duration, so it is recorded as a
cold-start observation rather than assumed warm. No model was unloaded,
reloaded deliberately or modified.

## Configuration probe

The full benchmark used `num_predict: 96`, which truncated many otherwise
valid JSON responses. The three-request probe raised `num_predict` to 256 and
added explicit instructions to return all fields, keep the reason short, use
`here` for an unnamed target, and never invent a target.

- `qwen3:4b-instruct`: valid; preserved the correct Forest decision but
  normalized `value_text` to `Forest`, losing the inferred-match signal.
- `xLAM-2-1b-fc-r`: invalid; omitted required fields.
- `qwen3:8b`: valid; preserved `value_text: "woodland feel"`,
  `value_key: "Forest"`, and `match_type: "inferred"`.

This was a configuration probe, not a second accuracy benchmark. The 60-request
budget was exhausted before a complete rerun with the hardened prompt settings.

## Recommendation

Do not change the production inference model from this evidence alone. Keep the
existing baseline until a complete benchmark with the hardened prompt settings
and a fresh request budget is available.

For the next bounded evaluation, prefer `qwen3:8b` as the only candidate:
it was the only model with meaningful target-resolution and structured-output
performance, and it was the only one to preserve the semantic-equivalence signal
in the configuration probe. `xLAM-2-1b-fc-r` is fast but does not reliably emit
the required schema. The baseline `qwen3:4b-instruct` is materially weaker on
this task under both the full run and the probe.

Any future comparison must keep the same isolation boundaries, use sequential
requests only, and record malformed responses, unsupported proposals and
incorrect interpretations as failures.

## Evidence

- `docs/nibbler/evidence/stage4q-real-benchmark.json` — full bounded run.
- `docs/nibbler/evidence/stage4q-config-probe.json` — three-request probe.
- `scripts/bounded_ollama_benchmark.py` — separately packaged real-inference
  runner; the default `harness.benchmark` remains fully offline.
