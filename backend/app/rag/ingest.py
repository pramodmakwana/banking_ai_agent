"""Ingest the policy corpus: parse, chunk, embed, upsert (RAG-1).

``python -m app.rag.ingest [--path ../data/policies]``
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import PolicyChunk, PolicyDocument
from app.llm.client import LLMClient
from app.rag.chunker import parse_policy

log = logging.getLogger(__name__)

DEFAULT_CORPUS = Path(__file__).resolve().parents[3] / "data" / "policies"


def ingest_corpus(db: Session, llm: LLMClient, root: Path = DEFAULT_CORPUS) -> dict[str, int]:
    stats = {"documents": 0, "unchanged": 0, "chunks": 0}
    for path in sorted(root.glob("*.md")):
        meta, chunks = parse_policy(path)
        existing = db.scalar(
            select(PolicyDocument).where(
                PolicyDocument.policy_id == meta.policy_id, PolicyDocument.version == meta.version
            )
        )
        if existing and existing.sha256 == meta.sha256:
            stats["unchanged"] += 1
            continue
        if existing:
            db.execute(delete(PolicyChunk).where(PolicyChunk.document_id == existing.id))
            doc = existing
            doc.sha256 = meta.sha256
            doc.title = meta.title
        else:
            doc = PolicyDocument(
                policy_id=meta.policy_id,
                title=meta.title,
                version=meta.version,
                effective_date=meta.effective_date,
                source_path=path.name,
                sha256=meta.sha256,
            )
            db.add(doc)
        db.flush()

        texts = [f"{c.heading_path}\n{c.text}" for c in chunks]
        vectors = llm.embed(texts) if texts else []
        for chunk, vector in zip(chunks, vectors, strict=True):
            db.add(
                PolicyChunk(
                    chunk_id=chunk.chunk_id,
                    document_id=doc.id,
                    policy_id=chunk.policy_id,
                    section=chunk.section,
                    heading_path=chunk.heading_path,
                    text=chunk.text,
                    token_count=len(chunk.text.split()),
                    meta={
                        "citation": chunk.citation,
                        "version": meta.version,
                        "effective_date": str(meta.effective_date) if meta.effective_date else None,
                        "title": meta.title,
                    },
                    embedding=vector,
                )
            )
        stats["documents"] += 1
        stats["chunks"] += len(chunks)
        log.info("ingested policy", extra={"policy_id": meta.policy_id, "chunks": len(chunks)})
    db.commit()
    return stats


def main() -> None:
    from app.core.logging import configure_logging
    from app.db.session import get_sessionmaker

    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=DEFAULT_CORPUS)
    args = parser.parse_args()
    configure_logging()
    with get_sessionmaker()() as db:
        print(ingest_corpus(db, LLMClient(), args.path))


if __name__ == "__main__":
    main()
