"""The interface every model provider adapter implements."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.llm.types import ChatRequest, ChatResponse


class ProviderError(RuntimeError):
    """A provider call failed in a way worth retrying (timeouts, 5xx, rate limits)."""


class ProviderTimeout(ProviderError):
    """A local model was still writing when the time ran out. Not retried: the same request
    on the same machine takes just as long again."""


class ProviderRefusal(RuntimeError):
    """The model declined the request. Not retried; the case goes to a human."""


class LLMProvider(ABC):
    name: str
    #: External providers get PII-redacted input (SEC-1).
    external: bool = True

    @abstractmethod
    def chat(self, request: ChatRequest) -> ChatResponse: ...

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        raise NotImplementedError(f"{self.name} does not provide embeddings")
