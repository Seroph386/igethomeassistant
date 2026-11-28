# Stage 4N validation results

This is the pre-remediation snapshot. Current results and finding-by-finding
evidence are in [Stage 4N-R remediation](stage4nr_review.md).

Recorded locally in the `igethomeassistant` checkout on branch
`stage4n/integration-foundation`, based on local checkpoint `4392d77`. No remote
job was run, no production Home Assistant file/state was changed, and no push,
merge, tag or publication was performed.

| Check | Command | Result |
|---|---|---|
| Portable unit tests | `python3 -m unittest discover -s tests -t .` | `Ran 73 tests` — `OK (skipped=10)` |
| Real HA API compatibility tests | `/data/v2/cache/opencode/nibbler-ha314-venv/bin/python -m unittest discover -s tests -t .` | `Ran 73 tests` — `OK` |
| Fixture replay | `python3 -m harness.replay` | `25/25 fixtures passed` |
| Repository hygiene | `python3 scripts/check_hygiene.py` | `hygiene ok: 109 files checked` |
| Byte compilation | `python3 -m compileall -q custom_components/nibbler harness nibbler_core tests scripts` | clean |
| Whitespace/diff | `git diff --check` | clean |

The 10 skipped tests are the real-Home-Assistant compatibility class when the
suite is run with the plain system Python, which has no `homeassistant` package.
The same class runs under the isolated HA 2026.11.3 venv.

## Two test environments

### Portable stdlib environment

The system Python 3.13 environment has no `homeassistant`, `voluptuous`,
`aiohttp`, `pytest`, `yaml` or `pytest_homeassistant_custom_component`. It runs:

- all Stage 4M harness tests and the 25 fixture replays unchanged;
- portable settings and `OutcomeStore` tests;
- boundary tests proving that the shared core has no Home Assistant or network
  imports.

These are synthetic/offline tests. They prove contract behavior, not real HA API
compatibility.

### Isolated real HA 2026.11.3 environment

A standalone Python 3.14.2 interpreter and venv were bootstrapped under
`/data/v2/cache/opencode/` using `uv`. Home Assistant `2026.11.3` was installed
there only. The conversation integration's declared requirements
(`gazetteer-matcher==1.1.0`, `hassil==3.12.1`, `home-assistant-intents==2026.10.27`)
were installed in that temporary venv so the real conversation classes could be
imported.

The HA compatibility suite imports the real:

- `ConversationEntity`, `ConversationInput`, `ConversationResult`,
  `IntentResponse` and `ConversationEntityFeature`;
- `ConfigFlow`, `OptionsFlow` and `ConfigFlowResult`-typed flow methods;
- `SupportsResponse.OPTIONAL` service registration path;
- manifest and `voluptuous` schema contracts.

It exercises `async_process` with real HA input/result objects, a real
`IntentResponse`, an in-memory fake `hass`, the real router, mocked Ollama and
no service calls. No production HA instance was started, restarted or modified.

This is real API import/signature compatibility testing with in-memory runtime
fakes. It is not a full Home Assistant test-harness integration test and not a
live pipeline test.

## Required behavior covered

The Stage 4M required cases remain explicit tests and fixture replays. Stage 4N
adds coverage for:

- deterministic settings normalization and option boundaries;
- credentials embedded in an inference URL being rejected;
- allowlists narrowing but never widening authorization;
- `mock_ollama` and `apply_disabled` being forced true;
- structured outcome validation, acknowledgement, duplicate handling, TTL and
  origin binding;
- config-entry lifecycle registration/action setup;
- selectable, tool-free conversation entity behavior;
- recorded outcome consumption on a direct agent turn with apply still disabled;
- caller-origin binding for `nibbler.record_outcome`;
- TTL pruning of acknowledgement and delivered-event dedupe state;
- options-flow known-target edits replacing stale normalized values;
- deterministic metadata filtering, verification labels, model compatibility and
  local corrections;
- live `effect_list` precedence and pre-apply revalidation;
- discovery without activation, Ollama requests or device service calls;
- no service calls, no network calls and no device state changes in any test.

## Packaging and hygiene evidence

- One implementation of routing, sessions, contracts, handoff, authorization and
  capabilities is under `custom_components/nibbler/core/`.
- `nibbler_core/` and `harness/*.py` are shims to that implementation; the
  Stage 4M fixtures were not modified.
- No fixture or report contains credentials, private endpoints, household
  identifiers, raw production traces, backups or production paths.
- Generated `__pycache__` directories and `.pyc` files are excluded from the
  hygiene count and remain gitignored; they are not part of the source payload.
- GitHub Actions workflow definitions remain definitions only and were not
  executed remotely.

These results validate the local foundation. They do not substitute for the
live validation listed in `remaining_limitations.md`.
