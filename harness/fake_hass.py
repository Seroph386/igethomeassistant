"""In-memory Home Assistant fakes.

Service calls are recorded, never performed. There is no scheduler, HTTP
client, database, event loop side effect, or device access in this module.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .models import ScriptCall, ScriptResponse


@dataclass
class FakeState:
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)


class FakeStateStore:
    def __init__(self) -> None:
        self._states: dict[str, FakeState] = {}

    def set(self, entity_id: str, state: str, attributes: dict[str, Any] | None = None) -> None:
        self._states[entity_id] = FakeState(state=state, attributes=dict(attributes or {}))

    def get(self, entity_id: str) -> FakeState | None:
        state = self._states.get(entity_id)
        if state is None:
            return None
        return FakeState(state=state.state, attributes=dict(state.attributes))

    def remove(self, entity_id: str) -> None:
        self._states.pop(entity_id, None)

    def entity_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._states))


ServiceHandler = Callable[[ScriptCall], Awaitable[ScriptResponse] | ScriptResponse]


class FakeServices:
    def __init__(self) -> None:
        self._handlers: dict[tuple[str, str], ServiceHandler] = {}
        self.calls: list[ScriptCall] = []

    def register(self, domain: str, service: str, handler: ServiceHandler) -> None:
        self._handlers[(domain, service)] = handler

    def register_response(
        self, domain: str, service: str, response: ScriptResponse
    ) -> None:
        async def handler(_call: ScriptCall) -> ScriptResponse:
            return response

        self.register(domain, service, handler)

    async def async_call(
        self,
        domain: str,
        service: str,
        *,
        target: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> ScriptResponse:
        call = ScriptCall(
            domain=domain,
            service=service,
            target=dict(target or {}),
            data=dict(data or {}),
        )
        self.calls.append(call)
        handler = self._handlers.get((domain, service))
        if handler is None:
            return ScriptResponse(
                status="unavailable",
                message=f"no fake handler for {domain}.{service}",
            )
        result = handler(call)
        if asyncio.iscoroutine(result):
            return await result
        return result

    def recorded(self) -> tuple[ScriptCall, ...]:
        return tuple(self.calls)

    def recorded_for(self, domain: str, service: str) -> tuple[ScriptCall, ...]:
        return tuple(
            call for call in self.calls if call.domain == domain and call.service == service
        )

    def clear(self) -> None:
        self.calls.clear()


@dataclass(frozen=True)
class FakeEvent:
    event_type: str
    data: dict[str, Any]


class FakeEventBus:
    def __init__(self) -> None:
        self.events: list[FakeEvent] = []

    async def async_fire(self, event_type: str, data: dict[str, Any]) -> None:
        self.events.append(FakeEvent(event_type=event_type, data=dict(data)))

    def recorded(self) -> tuple[FakeEvent, ...]:
        return tuple(self.events)


class FakeHass:
    """Minimal facade passed to harness components."""

    def __init__(self) -> None:
        self.states = FakeStateStore()
        self.services = FakeServices()
        self.bus = FakeEventBus()

    def reset_calls(self) -> None:
        self.services.clear()
