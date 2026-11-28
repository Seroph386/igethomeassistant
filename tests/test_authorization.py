"""Authorization compatibility option 2 tests."""

from __future__ import annotations

import unittest

from harness.authorization import verify_authorization
from harness.models import AuthorizationBoundary


def _script_boundary(entity_ids: set[str]) -> AuthorizationBoundary:
    return AuthorizationBoundary(
        source_type="label",
        source_id="label.test_authorized",
        entity_ids=frozenset(entity_ids),
    )


class AuthorizationTests(unittest.TestCase):
    def test_matching_source_without_allowlist_is_compatible(self) -> None:
        result = verify_authorization(
            configured=_script_boundary({"light.test_light"}),
            script_enforced=_script_boundary({"light.test_light"}),
        )
        self.assertTrue(result.compatible)
        self.assertEqual(result.effective_entities, frozenset({"light.test_light"}))

    def test_allowlist_may_restrict_but_not_expand(self) -> None:
        configured = AuthorizationBoundary(
            source_type="label",
            source_id="label.test_authorized",
            entity_ids=frozenset({"light.test_light", "light.test_second"}),
            allowlist=frozenset({"light.test_light"}),
        )
        result = verify_authorization(
            configured=configured,
            script_enforced=_script_boundary({"light.test_light", "light.test_second"}),
        )
        self.assertTrue(result.compatible)
        self.assertEqual(result.effective_entities, frozenset({"light.test_light"}))

        expanded = AuthorizationBoundary(
            source_type="label",
            source_id="label.test_authorized",
            entity_ids=frozenset({"light.test_light", "light.test_other"}),
            allowlist=frozenset({"light.test_light", "light.test_other"}),
        )
        blocked = verify_authorization(
            configured=expanded,
            script_enforced=_script_boundary({"light.test_light"}),
        )
        self.assertFalse(blocked.compatible)
        self.assertIn("expand", blocked.reason)

    def test_different_source_disables_apply(self) -> None:
        configured = AuthorizationBoundary(
            source_type="label",
            source_id="label.test_different",
            entity_ids=frozenset({"light.test_light"}),
        )
        result = verify_authorization(
            configured=configured,
            script_enforced=_script_boundary({"light.test_light"}),
        )
        self.assertFalse(result.compatible)
        self.assertIn("source differs", result.reason)


if __name__ == "__main__":
    unittest.main()
