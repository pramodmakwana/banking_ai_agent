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
        embedding_dim: int = 768,
    ) -> None:
        self.embedding_dim = embedding_dim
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
        # Deterministic bag-of-words hashing embedding, so similar texts are close.
        import hashlib
        import re

        out = []
        for text in texts:
            vec = [0.0] * self.embedding_dim
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                h = int(hashlib.md5(word.encode()).hexdigest(), 16)
                vec[h % self.embedding_dim] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            out.append([v / norm for v in vec])
        return out
