"""Retrieval evaluation (RAG metrics: recall@5 and MRR, with and without reranking).

``python -m evals.retrieval`` ingests the corpus into the configured database and
reports lexical-only, vector-only, hybrid and hybrid+rerank side by side.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.llm.client import LLMClient
from app.rag.rerank import NoopReranker, Reranker
from app.rag.search import PolicySearch, SearchConfig
from evals.dataset import DATASETS


class RetrievalQuery(BaseModel):
    query: str
    relevant: list[str]


def load_queries(version: str = "v0") -> list[RetrievalQuery]:
    path: Path = DATASETS / "retrieval" / version / "queries.jsonl"
    return [
        RetrievalQuery.model_validate(json.loads(line))
        for line in path.read_text().splitlines()
        if line.strip()
    ]


def evaluate(
    db: Session,
    llm: LLMClient,
    queries: list[RetrievalQuery],
    config: SearchConfig,
    reranker: Reranker | None = None,
) -> dict[str, float]:
    search = PolicySearch(db, llm, reranker or NoopReranker())
    recall = mrr = 0.0
    for q in queries:
        result = search.search(q.query, config)
        cites = [p.citation for p in result.passages]
        relevant = set(q.relevant)
        recall += len(relevant & set(cites[:5])) / len(relevant)
        mrr += next((1.0 / i for i, c in enumerate(cites, 1) if c in relevant), 0.0)
    n = len(queries) or 1
    return {"recall_at_5": recall / n, "mrr": mrr / n}


def compare(
    db: Session, llm: LLMClient, reranker: Reranker | None = None
) -> dict[str, dict[str, float]]:
    queries = load_queries()
    base = SearchConfig(k=5)
    variants = {
        "lexical": replace(base, use_vector=False),
        "vector": replace(base, use_lexical=False),
        "hybrid": base,
    }
    out = {name: evaluate(db, llm, queries, cfg) for name, cfg in variants.items()}
    if reranker is not None and not isinstance(reranker, NoopReranker):
        out["hybrid+rerank"] = evaluate(db, llm, queries, base, reranker)
    return out


def main() -> None:
    from app.core.config import get_settings
    from app.db.session import get_sessionmaker
    from app.rag.ingest import ingest_corpus
    from app.rag.rerank import get_reranker

    s = get_settings()
    llm = LLMClient()
    with get_sessionmaker()() as db:
        ingest_corpus(db, llm)
        results = compare(db, llm, get_reranker(s.rag_reranker, s.rag_reranker_model))
    for name, metrics in results.items():
        print(f"{name:<15} recall@5 {metrics['recall_at_5']:.3f}   MRR {metrics['mrr']:.3f}")


if __name__ == "__main__":
    main()
