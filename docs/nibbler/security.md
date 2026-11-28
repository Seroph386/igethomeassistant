# Public repository and runtime security rules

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
- Configured allowlists may restrict, but never expand, the authorization
  enforced by the four existing lighting scripts.
- Apply routes are disabled unless configured authorization agrees with script
  enforcement.
- Every execution revalidates target, authorization and effect compatibility.
- Explicit targets override context; invalid explicit targets are refused.
- Anonymous shared satellites cannot execute ordinal choices.
- Telemetry must be redacted and must not include raw wording or credentials.
