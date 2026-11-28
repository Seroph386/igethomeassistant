"""Synthetic fixture replay tests."""

from __future__ import annotations

import asyncio
from pathlib import Path
import unittest

from harness.replay import run_directory

FIXTURES = Path(__file__).parents[1] / "harness" / "fixtures"


class ReplayTests(unittest.TestCase):
    def test_all_synthetic_fixtures_pass(self) -> None:
        results = asyncio.run(run_directory(FIXTURES))
        failures = [
            f"{result.name}: {', '.join(result.failures)}"
            for result in results
            if not result.passed
        ]
        self.assertFalse(failures, "\n".join(failures))
        self.assertGreaterEqual(len(results), 25)

    def test_no_fixture_performs_a_light_domain_call(self) -> None:
        results = asyncio.run(run_directory(FIXTURES))
        for result in results:
            domains = {call["domain"] for call in result.decision["script_calls"]}
            self.assertNotIn("light", domains, result.name)


if __name__ == "__main__":
    unittest.main()
