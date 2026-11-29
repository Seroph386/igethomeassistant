# Stage 4Q bounded semantic inference

Status: **offline harness and integration foundation only**. No production Home
Assistant configuration, installed integration, automation, script, device,
Ollama server or Home Assistant Core instance was changed. The production
runtime still has no semantic provider configured, so it remains fail-closed for
semantic turns.

## Boundaries

The semantic layer interprets a natural request into a structured **proposal**.
It never grants execution authority:

- deterministic handlers run first; inference is called only when no handler
  claims the turn and the turn is not agent-owned or a known native command;
- one bounded provider call is allowed per turn;
- the prompt contains only user-facing capability names, target labels, effect
  values, bounded text and, when available, the live satellite area name;
- entity IDs, service names, script IDs, label IDs, authorization sources and
  raw device state never enter the prompt;
- unexposed entities are excluded from prompt candidates and from implicit area
  discovery, including when named explicitly;
- model output is validated against the exact candidate set before it can be
  used. Exact wording wins over an inferred equivalent; an unsupported value is
  rejected; low-confidence actionable proposals are rejected;
- area/group targets and effect support are re-resolved from live host facts,
  and per-member authorization is checked again before execution;
- all user-facing speech comes from the same discovery/execution result path as
  deterministic routing.

The proposal schema is closed and records intent, capability, target text,
user wording, exact candidate key, confidence and reason. Accepted proposals
carry `exact` or `inferred` provenance in telemetry; deterministic decisions
carry `deterministic`.

## Coverage

`tests/test_stage4q_semantic.py` is household-agnostic and uses scripted fake
inference only. It covers:

- ordinary effect requests without the word “effect” staying deterministic;
- semantically equivalent wording resolving to an exact supported value;
- exact supported values taking precedence over inferred equivalents;
- explicit targets overriding satellite room context;
- unsupported and genuinely ambiguous effects failing closed;
- explicit unexposed targets being neither disclosed nor executed;
- native color commands deferring to the pipeline and disarming pending
  context;
- discovery-to-action consistency through presented ordinal choices;
- unfamiliar effect catalogs rejecting values that are not live candidates;
- prompt bounds and exclusion of unexposed inventory;
- low-confidence proposals and bounded inference telemetry.

The Stage 4O runtime fixtures and all prior regressions remain unchanged.

## Synthetic benchmark

`python3 -m harness.benchmark` runs eight offline scenarios and prints separate
quality, prompt-size and latency summaries. A `run_benchmark()` result is also
asserted by the unit suite, and both GitHub Actions workflows run the command.

The local Python 3.13.5 run for this branch reported:

- proposal quality: `8/8`;
- prompt size: `869`–`894` characters, maximum below the `3000`-character test
  bound;
- scripted provider latency: `0.001`–`0.005` ms;
- deterministic processing: `0.017`–`1.181` ms.

These are synthetic measurements. They validate structure, compactness and
separation of metrics; they are **not** real model quality, token, Ollama,
Home Assistant pipeline or device latency measurements.

## Validation evidence

The branch was committed as `4976e4b` and pushed to
`stage4q/bounded-semantic-inference`. Local checks passed: `134` unit tests
(`OK (skipped=16)`), the same `134` tests under the isolated HA 2026.11.3 venv
(`OK`), `25/25` fixture replays, repository hygiene, byte compilation and
`git diff --check`. The benchmark above ran again locally with `8/8` quality and
a `894`-character maximum prompt.

GitHub Actions on commit `4976e4b` reported:

| Workflow | Run | Conclusion |
|---|---|---|
| Validate | `46213647248` | `success` |
| Stage 4O runtime validation | `46213647253` | `success` |

The runtime run produced evidence artifact `stage4o-evidence-46213647253`
(`sha256:fdba3ff249a2abe4de4b484ea6c5e9a8c0756a4081db2cb7f82879db8250a2e9`).
Its inference endpoint is a fake at `http://ollama.invalid`; no real Ollama
request, model-quality measurement or production device action occurred.

## Remaining boundary

A native-first command that terminates before Nibbler receives the turn still
cannot be continued or authorized by this layer. Stale contextual execution
therefore remains blocked. Relaxing that interlock requires continuation
ownership and independent authorization and is not authorized here.
