"""Hybrid policy search: Postgres full text + pgvector, fused with RRF, then reranked.

RAG-2: lexical and vector candidates, merged with reciprocal rank fusion.
RAG-3: top candidates reranked before the best ``k`` reach the model.
RAG-5: when nothing clears the relevance threshold, ``found`` is False and the
agent must say the policy was not found rather than answer from memory.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import PolicyChunk
from app.llm.client import LLMClient
from app.rag.rerank import NoopReranker, Reranker

RRF_K = 60

_LEXICAL_SQL = text(
    """
    SELECT id, ts_rank_cd(tsv, q) AS score
    FROM policy_chunks,
         to_tsquery('english', replace(plainto_tsquery('english', :query)::text, '&', '|')) q
    WHERE tsv @@ q AND document_id = ANY(:documents)
    ORDER BY score DESC
    LIMIT :limit
    """
)

# The version of each policy in force on a date: the latest effective on or before it.
# Versions with no effective date count as always in force (RAG-6).
_IN_FORCE_SQL = text(
    """
    SELECT DISTINCT ON (policy_id) id
    FROM policy_documents
    WHERE effective_date IS NULL OR CAST(:as_of AS date) IS NULL OR effective_date <= :as_of
    ORDER BY policy_id, effective_date DESC NULLS LAST, created_at DESC
    """
)


class Passage(BaseModel):
    chunk_id: str
    citation: str  # e.g. KYC-001#3.2
    policy_id: str
    section: str | None
    title: str
    heading_path: str
    text: str
    score: float
    similarity: float | None = None
    lexical_rank: int | None = None
    vector_rank: int | None = None


class SearchResult(BaseModel):
    query: str
    found: bool
    passages: list[Passage]
    reranker: str


@dataclass
class SearchConfig:
    k: int = 5
    candidates: int = 25  # merged top-N passed to the reranker (RAG-3: 20 to 30)
    min_similarity: float = 0.5  # RAG-5 threshold on cosine similarity
    use_lexical: bool = True
    use_vector: bool = True
    policy_ids: list[str] = field(default_factory=list)
    # Search only the policy versions in force on this date (the application date), so a
    # case is judged by the rules that applied when the customer applied. None = latest.
    as_of: date | None = None


def rrf(rankings: list[list[uuid.UUID]], k: int = RRF_K) -> dict[uuid.UUID, float]:
    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


class PolicySearch:
    def __init__(self, db: Session, llm: LLMClient, reranker: Reranker | None = None) -> None:
        self.db = db
        self.llm = llm
        self.reranker = reranker or NoopReranker()

    def search(self, query: str, config: SearchConfig | None = None) -> SearchResult:
        cfg = config or SearchConfig()
        lexical: list[uuid.UUID] = []
        vector: list[uuid.UUID] = []
        similarity: dict[uuid.UUID, float] = {}

        documents = [r.id for r in self.db.execute(_IN_FORCE_SQL, {"as_of": cfg.as_of})]
        if cfg.use_lexical:
            rows = self.db.execute(
                _LEXICAL_SQL, {"query": query, "limit": cfg.candidates, "documents": documents}
            )
            lexical = [r.id for r in rows]
        if cfg.use_vector:
            qvec = self.llm.embed([query])[0]
            distance = PolicyChunk.embedding.cosine_distance(qvec)
            stmt = (
                select(PolicyChunk.id, distance.label("d"))
                .where(PolicyChunk.embedding.is_not(None), PolicyChunk.document_id.in_(documents))
                .order_by(distance)
                .limit(cfg.candidates)
            )
            for row in self.db.execute(stmt):
                vector.append(row.id)
                similarity[row.id] = 1.0 - float(row.d)

        fused = rrf([r for r in (lexical, vector) if r])
        ranked_ids = sorted(fused, key=lambda i: fused[i], reverse=True)[: cfg.candidates]
        if not ranked_ids:
            return SearchResult(query=query, found=False, passages=[], reranker=self.reranker.name)

        chunks = {
            c.id: c
            for c in self.db.scalars(select(PolicyChunk).where(PolicyChunk.id.in_(ranked_ids)))
        }
        if cfg.policy_ids:
            ranked_ids = [i for i in ranked_ids if chunks[i].policy_id in cfg.policy_ids]
        ordered = [chunks[i] for i in ranked_ids]
        scores = self.reranker.score(query, [f"{c.heading_path}\n{c.text}" for c in ordered])
        reranked = sorted(zip(ordered, scores, strict=True), key=lambda p: p[1], reverse=True)

        passages = [
            Passage(
                chunk_id=c.chunk_id,
                citation=c.meta.get("citation", f"{c.policy_id}#{c.section}"),
                policy_id=c.policy_id,
                section=c.section,
                title=c.meta.get("title", c.policy_id),
                heading_path=c.heading_path,
                text=c.text,
                score=score,
                similarity=similarity.get(c.id),
                lexical_rank=lexical.index(c.id) + 1 if c.id in lexical else None,
                vector_rank=vector.index(c.id) + 1 if c.id in vector else None,
            )
            for c, score in reranked[: cfg.k]
        ]
        best_similarity = max((p.similarity or 0.0 for p in passages), default=0.0)
        has_lexical = any(p.lexical_rank is not None for p in passages)
        found = best_similarity >= cfg.min_similarity or (not cfg.use_vector and has_lexical)
        return SearchResult(
            query=query, found=found, passages=passages, reranker=self.reranker.name
        )


def build_search(db: Session, llm: LLMClient | None = None) -> PolicySearch:
    from app.core.config import get_settings
    from app.llm import get_llm_client
    from app.rag.rerank import get_reranker

    s = get_settings()
    return PolicySearch(
        db, llm or get_llm_client(), get_reranker(s.rag_reranker, s.rag_reranker_model)
    )


def default_config() -> SearchConfig:
    from app.core.config import get_settings

    s = get_settings()
    return SearchConfig(
        k=s.rag_top_k,
        candidates=s.rag_candidates,
        min_similarity=s.rag_min_similarity,
        use_vector=s.rag_use_vector,
    )
