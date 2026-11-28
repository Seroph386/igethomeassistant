# Stage 4M validation results

Recorded locally in the `igethomeassistant` checkout on branch
`stage4m/isolated-harness`. No remote job was run and nothing was committed.

| Check | Command | Result |
|---|---|---|
| Unit tests | `python3 -m unittest discover -s tests -t .` | `Ran 36 tests` — `OK` |
| Fixture replay | `python3 -m harness.replay` | `25/25 fixtures passed` |
| Repository hygiene | `python3 scripts/check_hygiene.py` | `hygiene ok: 87 files checked` |
| Byte compilation | `python3 -m compileall -q harness tests scripts` | clean |
| Whitespace/diff | `git diff --check` | clean |

`pytest` is not installed in this environment, so the suite uses Python's
standard-library `unittest`. The GitHub Actions workflow is included as a
definition only; it was not executed remotely.

## Required cases covered by tests

The named Stage 4M required cases are explicit test methods in
`tests/test_stage4m_cases.py` and are also represented by synthetic fixtures in
`harness/fixtures/`:

- successful Stage 4J command seeds the correct session;
- Stage 4J clarification seeds ordered pending choices;
- Stage 4J refusal invalidates actionable context;
- missing, duplicate or mismatched handoff events;
- normal pipeline routing versus agent-owned continuation;
- direct conversation API calls versus pipeline calls;
- unrelated native commands during pending clarification;
- native and custom paths cannot both execute the same request;
- concurrent session and origin isolation;
- expired context and restart behavior.

## Scope evidence

- No fixture performs a `light.*` service call; script calls are recorded only
  in memory by `FakeHass`.
- No test imports a network library or contacts Ollama.
- No test writes under `/homeassistant` or changes production state.
- The hygiene check rejects forbidden path classes and private endpoint
  patterns.

These results validate the offline design only. They do not substitute for the
live validation listed in `remaining_limitations.md`.
