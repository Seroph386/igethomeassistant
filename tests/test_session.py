"""Session isolation and single-use tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from harness.models import Choice, Origin, TargetContext, TurnInput
from harness.session import SessionStore


def _turn(origin: Origin, conversation_id: str = "conv-test") -> TurnInput:
    return TurnInput(text="test", conversation_id=conversation_id, origin=origin)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_sessions_are_isolated_by_origin(self) -> None:
        store = SessionStore()
        first = await store.get_or_create(_turn(Origin("user", "user-a")))
        second = await store.get_or_create(_turn(Origin("user", "user-b")))
        self.assertNotEqual(first.key, second.key)

        first.last_target = TargetContext(
            entity_id="light.test_light",
            friendly_name="Test Light",
            source="explicit",
            original_text="Test Light",
        )
        self.assertIsNone(
            (await store.get(_turn(Origin("user", "user-b")))).last_target
        )

    async def test_expired_session_is_discarded(self) -> None:
        store = SessionStore()
        session = await store.get_or_create(_turn(Origin("device", "device-a")))
        past = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.expires_at = past.isoformat(timespec="seconds").replace("+00:00", "Z")

        self.assertIsNone(await store.get(_turn(Origin("device", "device-a"))))
        self.assertEqual(await store.snapshot(), ())

    async def test_pending_choices_are_single_use(self) -> None:
        store = SessionStore()
        session = await store.get_or_create(_turn(Origin("user", "user-a")))
        choices = (Choice(index=1, label="Aurora", effect_key="aurora"),)
        token = await store.set_pending(session, choices)
        self.assertEqual(session.single_use_token, token)

        session.consume_choice()
        self.assertEqual(session.pending_choices, ())
        self.assertFalse(session.awaiting_followup)
        self.assertIsNone(session.single_use_token)


if __name__ == "__main__":
    unittest.main()
