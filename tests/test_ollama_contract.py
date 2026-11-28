"""Structured Ollama contract tests."""

from __future__ import annotations

import asyncio
import unittest

from harness.contracts import (
    OLLAMA_FORMAT_SCHEMA,
    ContractError,
    build_classification_system_prompt,
    validate_ollama_payload,
)
from harness.models import OllamaRequest
from harness.ollama_client import FakeOllamaClient


class OllamaContractTests(unittest.TestCase):
    def test_valid_payload_is_accepted(self) -> None:
        response = validate_ollama_payload(
            {
                "schema_version": 1,
                "route": "followup_ordinal",
                "confidence": 0.75,
                "choice_index": 2,
            }
        )
        self.assertEqual(response.route, "followup_ordinal")
        self.assertEqual(response.choice_index, 2)

    def test_unknown_fields_and_out_of_range_values_are_rejected(self) -> None:
        with self.assertRaises(ContractError):
            validate_ollama_payload(
                {
                    "schema_version": 1,
                    "route": "clarify",
                    "confidence": 0.1,
                    "entity_id": "light.test_light",
                }
            )
        with self.assertRaises(ContractError):
            validate_ollama_payload(
                {"schema_version": 1, "route": "clarify", "confidence": 2}
            )

    def test_route_can_be_scoped_to_a_single_branch(self) -> None:
        with self.assertRaises(ContractError):
            validate_ollama_payload(
                {"schema_version": 1, "route": "lighting_apply", "confidence": 0.9},
                allowed_routes=("followup_ordinal",),
            )

    def test_request_has_no_tools_and_prompt_has_no_entity_ids(self) -> None:
        prompt = build_classification_system_prompt(
            {"options": ["Aurora", "Volcano"], "targets": ["Test Room"]}
        )
        request = OllamaRequest(
            model="test-model",
            system=prompt,
            user="Original wording: Use the second one",
            format_schema=dict(OLLAMA_FORMAT_SCHEMA),
        )
        payload = request.to_dict()
        self.assertNotIn("tools", payload)
        self.assertNotIn("light.test_light", prompt)
        self.assertIn("Test Room", prompt)

    def test_fake_client_reports_malformed_output_without_network(self) -> None:
        async def _run() -> None:
            client = FakeOllamaClient(
                responses=[{"schema_version": 1, "route": "bad", "confidence": 0.5}]
            )
            request = client.build_request(system="system", user="user")
            outcome = await client.classify(request)
            self.assertIsNone(outcome.response)
            self.assertIn("invalid_response", outcome.error or "")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
