"""Authorization compatibility checks for the approved option 2 policy."""

from __future__ import annotations

from .models import AuthorizationBoundary, AuthorizationCheck


def verify_authorization(
    *, configured: AuthorizationBoundary, script_enforced: AuthorizationBoundary
) -> AuthorizationCheck:
    """Verify UI configuration against the existing script boundary.

    Configured allowlists may narrow the effective set, but they must never
    expand it. A different authorization source disables apply routes.
    """

    if configured.source_type != script_enforced.source_type:
        return AuthorizationCheck(
            compatible=False,
            reason="authorization source type differs from script enforcement",
            effective_entities=frozenset(),
        )

    if configured.source_id != script_enforced.source_id:
        return AuthorizationCheck(
            compatible=False,
            reason="configured authorization source differs from script enforcement",
            effective_entities=frozenset(),
        )

    outside = configured.allowlist - script_enforced.entity_ids
    if outside:
        return AuthorizationCheck(
            compatible=False,
            reason="configured allowlist would expand script authorization",
            effective_entities=frozenset(),
        )

    effective = configured.effective_entities
    if not effective:
        return AuthorizationCheck(
            compatible=False,
            reason="no authorized entities remain after restriction",
            effective_entities=frozenset(),
        )

    return AuthorizationCheck(
        compatible=True,
        reason="configured authorization agrees with script enforcement",
        effective_entities=effective,
    )
