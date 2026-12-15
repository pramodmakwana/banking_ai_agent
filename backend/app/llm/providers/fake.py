"""Deterministic provider for unit tests and offline CI runs."""

from __future__ import annotations

from collections.abc import Callable

from app.llm.providers.base import LLMProvider
from app.llm.types import ChatRequest, ChatResponse, Usage

Handler = Callable[[ChatRequest], ChatResponse]


class FakeProvider(LLMProvider):
    """Returns scripted responses. ``handler`` wins over the ``responses`` queue."""

    def __init__(
        self,
        name: str = "fake",
        responses: list[ChatResponse] | None = None,
        handler: Handler | None = None,
        external: bool = False,
    ) -> None:
        self.name = name
        self.external = external
        self._responses = list(responses or [])
        self._handler = handler
        self.requests: list[ChatRequest] = []

    def chat(self, request: ChatRequest) -> ChatResponse:
        self.requests.append(request)
        if self._handler:
            return self._handler(request)
        if self._responses:
            return self._responses.pop(0)
        return ChatResponse(provider=self.name, model=request.model, text="", usage=Usage())

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        # Cheap deterministic pseudo-embedding: character histogram, 16 dims.
        out = []
        for text in texts:
            vec = [0.0] * 16
            for ch in text.lower():
                vec[ord(ch) % 16] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            out.append([v / norm for v in vec])
        return out
