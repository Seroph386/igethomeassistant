# Public repository and runtime security rules

Stage 4N-R supersedes the earlier runtime expectations below: apply is now
unconditionally disabled, no live script-policy/label verifier is claimed, and
external `record_outcome` calls are rejected. See [Stage 4N-R](stage4nr_review.md).

## Repository

This repository is public. Do not commit:

- credentials, tokens, API keys or pairing codes;
- `secrets.yaml`, `.storage/`, `.cloud/` or Home Assistant databases;
- backups, raw conversation traces or operational reports containing home data;
- household entity inventories, room names, satellite IDs or private addresses;
- unsanitized log files.

All harness fixtures use synthetic IDs such as `light.test_light`,
`label.test_authorized`, `conv-test-001` and `http://ollama.invalid`.
`python3 scripts/check_hygiene.py` checks the generic categories before CI.

## Runtime policy for the future integration

- Ollama receives classification text only, never Home Assistant tools.
- Structured model output is validated before it can affect routing.
- Configured allowlists may restrict, but never expand, a freshly verified
  script-enforced boundary. Without live script/label evidence, execution is
  refused.
- Stage 4N-R keeps every apply route disabled; the hard gateway never reaches
  Home Assistant's service dispatcher.
- Every in-process validated execution rechecks target, authorization and live
  effect compatibility; no external caller can bypass that path.
- Explicit targets override context; invalid explicit targets are refused.
- Anonymous shared satellites cannot execute ordinal choices.
- Telemetry must be redacted and must not include raw wording or credentials.
