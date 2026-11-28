"""Stage 4M boundary checks: offline harness only, no installable integration."""

from __future__ import annotations

from pathlib import Path
import unittest

import harness

REPO_ROOT = Path(__file__).parents[1]
FORBIDDEN_IMPORTS = ("aiohttp", "httpx", "requests", "socket", "urllib.request")


class HarnessBoundaryTests(unittest.TestCase):
    def test_version_is_pre_alpha(self) -> None:
        self.assertEqual(harness.__version__, "0.0.0.dev0")
        self.assertTrue(harness.PRE_ALPHA)

    def test_no_installable_custom_integration_exists_yet(self) -> None:
        self.assertFalse((REPO_ROOT / "custom_components" / "nibbler").exists())

    def test_harness_has_no_network_imports(self) -> None:
        for path in (REPO_ROOT / "harness").glob("*.py"):
            source = path.read_text(encoding="utf-8")
            for forbidden in FORBIDDEN_IMPORTS:
                self.assertNotIn(f"import {forbidden}", source, path.name)
                self.assertNotIn(f"from {forbidden}", source, path.name)

    def test_every_fixture_is_marked_synthetic(self) -> None:
        import json

        for path in (REPO_ROOT / "harness" / "fixtures").glob("*.json"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(payload.get("synthetic"), True, path.name)


if __name__ == "__main__":
    unittest.main()
