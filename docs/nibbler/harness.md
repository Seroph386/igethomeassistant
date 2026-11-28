# Nibbler offline harness (Stage 4M)

This repository contains a **pre-alpha, offline harness** for the planned
Nibbler conversation integration. It is not installable in Home Assistant and
is not a custom integration.

## Boundaries

The harness:

- runs with synthetic fixtures only;
- records service calls in memory instead of performing them;
- uses a fake Ollama client with scripted JSON payloads;
- never imports Home Assistant;
- never writes to `/homeassistant`;
- never changes an agent, pipeline, configuration entry, device or entity;
- never commits, pushes, tags or publishes anything.

Version `0.0.0.dev0` is reserved for this harness. The first installable
integration will be `0.1.0`.

## Layout

```text
harness/
  models.py              synthetic contracts and decision models
  contracts.py           strict Ollama and handoff validation
  fake_hass.py           in-memory state/service/event fakes
  session.py             caller-isolated in-memory session store
  handoff.py             structured context handoff transports
  stage4j.py             simulated Stage 4J outcome producer
  telemetry.py           injectable routing/latency telemetry
  authorization.py       authorization compatibility checks
  capabilities/          modular capability handler interface + lighting module
  ollama_client.py       fake structured classifier
  router.py              deterministic-first routing
  replay.py              fixture runner
  fixtures/              synthetic scenario JSON
tests/                   standard-library unittest suite
scripts/check_hygiene.py public-repository safety checks
```

## Running locally

From the repository root:

```sh
python3 -m unittest discover -s tests -t . -v
python3 -m harness.replay
python3 scripts/check_hygiene.py
python3 -m compileall -q harness tests scripts
git diff --check
```

No package installation, Home Assistant instance or Ollama server is needed.

## What the harness validates

- explicit targets override remembered context;
- invalid/unauthorized explicit targets never fall back;
- omitted targets clarify locally;
- structured Stage 4J command outcomes seed target and accepted effect;
- clarification outcomes preserve ordered, single-use choices;
- refusal outcomes invalidate actionable context;
- missing, duplicate, mismatched, dropped and expired handoffs seed nothing;
- handoff is bound to conversation ID and caller/origin;
- a handoff cannot authorize an unapproved target or device action;
- normal pipeline calls, direct conversation calls and agent-owned continuation
  are distinct;
- unrelated native commands during pending clarification stay with the native
  path;
- each request has exactly one execution owner: native or custom, never both;
- concurrent sessions remain isolated by conversation and origin;
- restart loses in-memory session context;
- anonymous shared callers cannot execute ordinal choices;
- Ollama output is schema-validated and cannot name entities or services;
- model, context size, temperature, max tokens and keep-alive are configurable;
- configured authorization cannot expand the existing script boundary;
- routing spans and bounded events use an injectable clock;
- deterministic routes make no device-domain service calls.

See `structured_context_handoff_investigation.md` for the handoff findings,
`architecture_decisions.md` for the design decisions,
`validation_results.md` for the recorded local checks,
`remaining_limitations.md` for what is not proven, and
`integration_implementation_plan.md` for the proposed future work.
