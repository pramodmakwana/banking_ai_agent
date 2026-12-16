from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db.models import PolicyChunk
from app.db.session import DbSession
from app.rag.search import SearchResult, build_search, default_config

router = APIRouter(prefix="/api/v1/policies", tags=["policies"])


class SearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=2000)
    k: int = Field(default=5, ge=1, le=20)


class ChunkOut(BaseModel):
    chunk_id: str
    citation: str
    policy_id: str
    section: str | None
    heading_path: str
    text: str
    meta: dict[str, object]


@router.post("/search", response_model=SearchResult)
def search(body: SearchRequest, db: DbSession) -> SearchResult:
    cfg = default_config()
    cfg.k = body.k
    return build_search(db).search(body.query, cfg)


@router.get("/citations/{citation}", response_model=ChunkOut)
def get_citation(citation: str, db: DbSession) -> ChunkOut:
    """Resolve a citation such as ``KYC-001#3.2`` to its passage, for the UI (RAG-4)."""
    policy_id, _, section = citation.partition("#")
    chunk = db.scalars(
        select(PolicyChunk)
        .where(PolicyChunk.policy_id == policy_id, PolicyChunk.section == section)
        .order_by(PolicyChunk.chunk_id.desc())
    ).first()
    if chunk is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "citation not found")
    return ChunkOut(
        chunk_id=chunk.chunk_id,
        citation=citation,
        policy_id=chunk.policy_id,
        section=chunk.section,
        heading_path=chunk.heading_path,
        text=chunk.text,
        meta=chunk.meta,
    )
