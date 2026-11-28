"""Fake Ollama client: structured classification only, no HTTP and no tools."""

from __future__ import annotations

from dataclasses import dataclass
from collections import deque
from typing import Any

from .contracts import OLLAMA_FORMAT_SCHEMA, ContractError, validate_ollama_payload
from .models import OllamaRequest, OllamaResponse


@dataclass(frozen=True)
class OllamaOutcome:
    request: OllamaRequest
    response: OllamaResponse | None
    error: str | None = None


class FakeOllamaClient:
    """Return scripted payloads without contacting an Ollama endpoint."""

    def __init__(
        self,
        *,
        model: str = "test-model",
        responses: list[dict[str, Any] | None] | None = None,
        options: dict[str, Any] | None = None,
        keep_alive: str | None = None,
        history_limit: int = 32,
    ) -> None:
        self.model = model
        self.responses = list(responses or [])
        self.options = dict(options or {})
        self.keep_alive = keep_alive
        self.requests: deque[OllamaRequest] = deque(maxlen=history_limit)

    def build_request(self, *, system: str, user: str) -> OllamaRequest:
        return OllamaRequest(
            model=self.model,
            system=system,
            user=user,
            format_schema=dict(OLLAMA_FORMAT_SCHEMA),
            options=dict(self.options),
            keep_alive=self.keep_alive,
        )

    async def classify(self, request: OllamaRequest) -> OllamaOutcome:
        self.requests.append(request)
        if not self.responses:
            return OllamaOutcome(request=request, response=None, error="timeout_or_unreachable")

        payload = self.responses.pop(0)
        if payload is None:
            return OllamaOutcome(request=request, response=None, error="timeout_or_unreachable")

        try:
            response = validate_ollama_payload(payload)
        except ContractError as exc:
            return OllamaOutcome(request=request, response=None, error=f"invalid_response: {exc}")
        return OllamaOutcome(request=request, response=response)

    def recorded(self) -> tuple[OllamaRequest, ...]:
        return tuple(self.requests)
