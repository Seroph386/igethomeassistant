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

## Remaining boundary

A native-first command that terminates before Nibbler receives the turn still
cannot be continued or authorized by this layer. Stale contextual execution
therefore remains blocked. Relaxing that interlock requires continuation
ownership and independent authorization and is not authorized here.
