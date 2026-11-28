"""Stage 4N boundary checks: shared core, one integration, offline harness."""

from __future__ import annotations

from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import harness

REPO_ROOT = Path(__file__).parents[1]
FORBIDDEN_IMPORTS = ("aiohttp", "httpx", "requests", "socket", "urllib.request")
INTEGRATION = REPO_ROOT / "custom_components" / "nibbler"


class HarnessBoundaryTests(unittest.TestCase):
    def test_version_is_pre_alpha(self) -> None:
        self.assertEqual(harness.__version__, "0.0.0.dev0")
        self.assertTrue(harness.PRE_ALPHA)

    def test_integration_foundation_exists_with_shared_core(self) -> None:
        for relative in (
            "manifest.json",
            "__init__.py",
            "config_flow.py",
            "options_flow.py",
            "conversation.py",
            "services.yaml",
            "strings.json",
            "core/router.py",
            "core/session.py",
            "core/capabilities/base.py",
        ):
            self.assertTrue((INTEGRATION / relative).is_file(), relative)

    def test_harness_and_core_have_no_network_imports(self) -> None:
        roots = (REPO_ROOT / "harness", INTEGRATION / "core")
        for root in roots:
            for path in root.glob("*.py"):
                source = path.read_text(encoding="utf-8")
                for forbidden in FORBIDDEN_IMPORTS:
                    self.assertNotIn(f"import {forbidden}", source, path.name)
                    self.assertNotIn(f"from {forbidden}", source, path.name)

    def test_portable_core_has_no_home_assistant_imports(self) -> None:
        for path in (INTEGRATION / "core").rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("import homeassistant", source, path.name)
            self.assertNotIn("from homeassistant", source, path.name)

    def test_every_fixture_is_marked_synthetic(self) -> None:
        import json

        for path in (REPO_ROOT / "harness" / "fixtures").glob("*.json"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(payload.get("synthetic"), True, path.name)

    def test_hygiene_ignores_generated_bytecode(self) -> None:
        import io

        from scripts import check_hygiene

        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "__pycache__"
            cache.mkdir()
            (cache / "secrets.yaml").write_text("ignored generated tree", encoding="utf-8")
            (root / "module.pyc").write_bytes(b"ignored")
            (root / "LICENSE").write_text("GNU GENERAL PUBLIC LICENSE", encoding="utf-8")
            output = io.StringIO()
            with patch.object(check_hygiene, "REPO_ROOT", root), redirect_stdout(output):
                result = check_hygiene.main()

        self.assertEqual(result, 0, output.getvalue())
        self.assertIn("hygiene ok: 1 files checked", output.getvalue())


if __name__ == "__main__":
    unittest.main()
