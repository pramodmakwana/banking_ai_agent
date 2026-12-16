"""Rerankers (RAG-3).

``bge`` uses a local cross-encoder (``BAAI/bge-reranker-base`` by default) through
sentence-transformers, installed with ``uv sync --extra rerank``. ``none`` keeps the
fused order, which is what CI uses and what the with/without-rerank eval compares.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Protocol


class Reranker(Protocol):
    name: str

    def score(self, query: str, passages: list[str]) -> list[float]: ...


class NoopReranker:
    name = "none"

    def score(self, query: str, passages: list[str]) -> list[float]:
        # Preserve the incoming order.
        return [float(len(passages) - i) for i in range(len(passages))]


class CrossEncoderReranker:
    name = "bge"

    def __init__(self, model_name: str = "BAAI/bge-reranker-base") -> None:
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "RAG_RERANKER=bge needs the rerank extra: uv sync --extra rerank"
            ) from exc
        self._model = CrossEncoder(model_name)

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        scores = self._model.predict([(query, p) for p in passages])
        return [float(s) for s in scores]


@lru_cache
def get_reranker(name: str, model_name: str = "BAAI/bge-reranker-base") -> Reranker:
    if name == "bge":
        return CrossEncoderReranker(model_name)
    return NoopReranker()
