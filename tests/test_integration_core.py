"""Portable integration-foundation tests that need no Home Assistant install."""

from __future__ import annotations

import json
from dataclasses import replace
import unittest

from custom_components.nibbler.const import (
    CONF_ALLOWLIST,
    CONF_APPLY_DISABLED,
    CONF_AUTHORIZATION_SOURCE,
    CONF_AUTHORIZED_ENTITY_IDS,
    CONF_EFFECTS,
    CONF_KNOWN_TARGETS,
    CONF_KNOWN_TARGETS_JSON,
    CONF_MOCK_OLLAMA,
    CONF_NAME,
    CONF_OLLAMA_BASE_URL,
    CONF_OLLAMA_MODEL,
    CONF_SESSION_TTL,
)
from custom_components.nibbler.outcomes import OutcomeStore
from custom_components.nibbler.schemas import effective_settings, normalize_settings
from harness.models import Origin, TurnInput


def _settings(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        CONF_NAME: "Test Agent",
        CONF_OLLAMA_BASE_URL: "http://inference.invalid",
        CONF_OLLAMA_MODEL: "test-model",
        CONF_AUTHORIZATION_SOURCE: "label:test-label",
        CONF_AUTHORIZED_ENTITY_IDS: "light.test_light, light.test_other",
        CONF_ALLOWLIST: "",
        CONF_KNOWN_TARGETS_JSON: (
            '{"Test Light": {"entity_id": "light.test_light", '
            '"friendly_name": "Test Light", "source": "configured", '
            '"original_text": "Test Light"}}'
        ),
        CONF_EFFECTS: "warm, cool",
        CONF_SESSION_TTL: 60,
    }
    payload.update(overrides)
    return payload


class SettingsTests(unittest.TestCase):
    def test_normalize_settings_is_deterministic_and_offline(self) -> None:
        first = normalize_settings(_settings())
        second = normalize_settings(_settings())
        self.assertEqual(first, second)
        self.assertTrue(first[CONF_MOCK_OLLAMA])
        self.assertTrue(first[CONF_APPLY_DISABLED])
        self.assertEqual(first[CONF_AUTHORIZED_ENTITY_IDS], ["light.test_light", "light.test_other"])

    def test_allowlist_can_only_restrict(self) -> None:
        settings = normalize_settings(_settings(**{CONF_ALLOWLIST: "light.test_light"}))
        self.assertEqual(settings[CONF_ALLOWLIST], ["light.test_light"])

        with self.assertRaises(ValueError):
            normalize_settings(_settings(**{CONF_ALLOWLIST: "light.outside"}))

    def test_options_cannot_widen_authorization_or_endpoint(self) -> None:
        stored = normalize_settings(_settings())
        changed = effective_settings(
            stored,
            {
                CONF_AUTHORIZATION_SOURCE: "label:other-label",
                CONF_AUTHORIZED_ENTITY_IDS: ["light.outside"],
                CONF_OLLAMA_BASE_URL: "http://other.invalid",
                CONF_EFFECTS: "warm, cool, pulse",
            },
        )
        self.assertEqual(changed[CONF_AUTHORIZATION_SOURCE], stored[CONF_AUTHORIZATION_SOURCE])
        self.assertEqual(
            changed[CONF_AUTHORIZED_ENTITY_IDS], stored[CONF_AUTHORIZED_ENTITY_IDS]
        )
        self.assertEqual(changed[CONF_OLLAMA_BASE_URL], stored[CONF_OLLAMA_BASE_URL])
        self.assertEqual(changed[CONF_EFFECTS], ["warm", "cool", "pulse"])

    def test_credentials_in_base_url_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            normalize_settings(
                _settings(**{CONF_OLLAMA_BASE_URL: "http://user:pass@inference.invalid"})
            )

    def test_options_known_targets_json_edits_are_applied(self) -> None:
        stored = normalize_settings(_settings())
        changed = effective_settings(
            stored,
            {
                CONF_KNOWN_TARGETS_JSON: json.dumps(
                    {
                        "Renamed Test Light": {
                            "entity_id": "light.test_light",
                            "friendly_name": "Renamed Test Light",
                            "source": "configured",
                            "original_text": "Renamed Test Light",
                        }
                    }
                )
            },
        )
        self.assertEqual(list(changed[CONF_KNOWN_TARGETS]), ["Renamed Test Light"])


class OutcomeStoreTests(unittest.IsolatedAsyncioTestCase):
    def _payload(self, event_id: str = "outcome-1", origin_kind: str = "user") -> dict[str, object]:
        return {
            "outcome_id": event_id,
            "conversation_id": "conversation-test",
            "origin_kind": origin_kind,
            "origin_id": "caller-test" if origin_kind != "anonymous" else None,
            "kind": "discovery",
            "prompt_text": "Available effects:",
            "target": {
                "entity_id": "light.test_light",
                "friendly_name": "Test Light",
                "source": "configured",
                "original_text": "Test Light",
            },
            "options": [
                {"index": 1, "label": "warm", "effect_key": "warm"},
                {"index": 2, "label": "cool", "effect_key": "cool"},
            ],
            "reason": "",
        }

    def _turn(self, origin_kind: str = "user") -> TurnInput:
        origin = (
            Origin(kind="anonymous")
            if origin_kind == "anonymous"
            else Origin(kind=origin_kind, id="caller-test")
        )
        return TurnInput(
            text="the second one",
            conversation_id="conversation-test",
            origin=origin,
            context_user_id=(
                "caller-test" if origin_kind == "user" else None
            ),
        )

    async def test_record_is_validated_acknowledged_and_single_use(self) -> None:
        store = OutcomeStore(60)
        ack = await store.record(self._payload())
        self.assertEqual(ack["status"], "accepted")
        self.assertTrue(ack["accepted"])
        self.assertTrue(ack["validated"])

        duplicate = await store.record(self._payload())
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertFalse(duplicate["accepted"])

        envelope = await store.read(self._turn())
        self.assertIsNotNone(envelope)
        self.assertEqual(envelope.event_id, "outcome-1")
        await store.clear(self._turn())
        self.assertIsNone(await store.read(self._turn()))

    async def test_outcome_is_bound_to_origin(self) -> None:
        store = OutcomeStore(60)
        await store.record(self._payload())
        self.assertIsNone(await store.read(self._turn(origin_kind="device")))

    async def test_outcome_is_bound_to_authenticated_caller(self) -> None:
        store = OutcomeStore(60)
        await store.record(self._payload())
        other_caller = replace(self._turn(), context_user_id="caller-other")
        self.assertIsNone(await store.read(other_caller))

    async def test_invalid_outcome_is_rejected(self) -> None:
        store = OutcomeStore(60)
        payload = self._payload()
        payload["kind"] = "apply"
        with self.assertRaises(ValueError):
            await store.record(payload)

    async def test_refusal_requires_a_reason(self) -> None:
        store = OutcomeStore(60)
        payload = self._payload()
        payload["kind"] = "refusal"
        payload.pop("target")
        payload.pop("options")
        with self.assertRaises(ValueError):
            await store.record(payload)
        payload["reason"] = "script_unauthorized"
        ack = await store.record(payload)
        self.assertEqual(ack["status"], "accepted")

    async def test_dedupe_state_is_pruned_with_records(self) -> None:
        store = OutcomeStore(60)
        turn = self._turn()
        await store.record(self._payload("outcome-prune-1"))
        self.assertEqual(len(store._acknowledged), 1)
        store._acknowledged["outcome-prune-1"]["expires_at"] = "2000-01-01T00:00:00Z"

        await store.clear(turn)
        self.assertIn("outcome-prune-1", store._delivered)
        store._delivered["outcome-prune-1"] = "2000-01-01T00:00:00Z"

        ack = await store.record(self._payload("outcome-prune-2"))
        self.assertEqual(ack["status"], "accepted")
        self.assertNotIn("outcome-prune-1", store._acknowledged)
        self.assertNotIn("outcome-prune-1", store._delivered)
        self.assertEqual(len(store._acknowledged), 1)


if __name__ == "__main__":
    unittest.main()
