"""Structured context handoff transport tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from harness.contracts import ContractError, validate_handoff_payload
from harness.fake_hass import FakeHass
from harness.handoff import (
    ChatLogMarkerTransport,
    EventHandoffTransport,
    HelperStateHandoffTransport,
    MemoryHandoffTransport,
    Stage4JOutcomeEventTransport,
)
from harness.models import HandoffEnvelope, Origin, TargetContext, TurnInput


def _envelope(
    conversation_id: str = "conv-test",
    origin_key: str = "user:user-a",
    event_id: str | None = None,
) -> HandoffEnvelope:
    now = datetime.now(timezone.utc)
    return HandoffEnvelope(
        kind="discovery",
        conversation_id=conversation_id,
        origin_key=origin_key,
        prompt_text="Available effects:",
        event_id=event_id or "evt-test-handoff",
        target=TargetContext(
            entity_id="light.test_light",
            friendly_name="Test Light",
            source="handoff",
            original_text="Test Light",
        ),
        created_at=(now - timedelta(seconds=1)).isoformat(timespec="seconds").replace("+00:00", "Z"),
        expires_at=(now + timedelta(seconds=60)).isoformat(timespec="seconds").replace("+00:00", "Z"),
    )


def _turn(origin: Origin, conversation_id: str = "conv-test") -> TurnInput:
    return TurnInput(text="next turn", conversation_id=conversation_id, origin=origin)


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_memory_transport_is_caller_bound_and_single_use(self) -> None:
        transport = MemoryHandoffTransport()
        await transport.write(_envelope())
        self.assertIsNotNone(await transport.read(_turn(Origin("user", "user-a"))))
        self.assertIsNone(await transport.read(_turn(Origin("user", "user-b"))))

        await transport.clear(_turn(Origin("user", "user-a")))
        self.assertIsNone(await transport.read(_turn(Origin("user", "user-a"))))

    async def test_helper_transport_uses_fake_state_only(self) -> None:
        hass = FakeHass()
        transport = HelperStateHandoffTransport(hass, "input_text.test_handoff")
        await transport.write(_envelope())

        state = hass.states.get("input_text.test_handoff")
        self.assertIsNotNone(state)
        self.assertEqual(state.state, "ready")

        envelope = await transport.read(_turn(Origin("user", "user-a")))
        self.assertIsNotNone(envelope)
        self.assertEqual(envelope.target.entity_id if envelope.target else None, "light.test_light")

        await transport.clear(_turn(Origin("user", "user-a")))
        self.assertEqual(hass.states.get("input_text.test_handoff").state, "idle")

    async def test_event_transport_is_not_replayable(self) -> None:
        hass = FakeHass()
        transport = EventHandoffTransport(hass)
        await transport.write(_envelope())

        self.assertEqual(len(hass.bus.recorded()), 1)
        self.assertIsNone(await transport.read(_turn(Origin("user", "user-a"))))

    async def test_chat_log_marker_round_trip_but_is_visible(self) -> None:
        transport = ChatLogMarkerTransport()
        speech = transport.encode(_envelope(), "Available effects: Aurora?")
        self.assertIn("[[nibbler-context:", speech)

        envelope = transport.read_from_contents(
            _turn(Origin("user", "user-a")), (speech,)
        )
        self.assertIsNotNone(envelope)
        self.assertEqual(envelope.kind if envelope else None, "discovery")

        wrong_caller = transport.read_from_contents(
            _turn(Origin("user", "user-b")), (speech,)
        )
        self.assertIsNone(wrong_caller)

    async def test_stage4j_event_transport_dedupes_and_can_be_missed(self) -> None:
        hass = FakeHass()
        transport = Stage4JOutcomeEventTransport(hass)
        envelope = _envelope(event_id="evt-stage4j-test")
        await transport.write(envelope)
        await transport.write(envelope)

        turn = _turn(Origin("user", "user-a"))
        first = await transport.read(turn)
        self.assertIsNotNone(first)
        self.assertEqual(first.event_id, "evt-stage4j-test")
        self.assertIsNone(await transport.read(turn))
        self.assertEqual(len(hass.bus.recorded()), 2)

        missed = Stage4JOutcomeEventTransport(hass)
        await missed.write(_envelope(event_id="evt-stage4j-missed"))
        missed.drop_pending()
        self.assertIsNone(await missed.read(turn))

    def test_handoff_contract_rejects_unknown_and_missing_fields(self) -> None:
        base = _envelope().to_dict()
        with self.assertRaises(ContractError):
            validate_handoff_payload({**base, "unexpected": "value"})

        missing = dict(base)
        missing.pop("event_id")
        with self.assertRaises(ContractError):
            validate_handoff_payload(missing)


if __name__ == "__main__":
    unittest.main()
