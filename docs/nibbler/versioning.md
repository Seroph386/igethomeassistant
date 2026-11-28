# Nibbler versioning

Nibbler versioning is independent of Home Assistant Core versions, repository
commits and the Stage 4x plan.

## Current pre-alpha

The offline harness is version `0.0.0.dev0`. It is not installable.

`v0.1.0` is reserved for the first installable custom integration under
`custom_components/nibbler/`.

## Proposed installable milestones

| Version | Meaning |
|---|---|
| `0.1.0` | First installable integration with UI config flow and discovery-only validation |
| `0.2.0` | Controlled explicit-target apply validation |
| `0.3.0` | Contextual follow-ups with session isolation |
| `1.0.0` | Stable candidate after the full test matrix and upgrade/rollback validation |

## Future release rules

- `manifest.json` is authoritative once an integration exists.
- `CHANGELOG.md` uses one section per version.
- Git tags use `nibbler-vX.Y.Z`.
- CI must verify tag, manifest and changelog agreement before release automation
  is added.
- HACS metadata and publication are deferred until an installable integration
  exists and passes validation.

No release workflow, HACS metadata or Git tag is part of Stage 4M.
