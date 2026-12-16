from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from app.api.schemas import ProviderStatus
from app.core.config import Stage
from app.db.session import DbSession
from app.llm import get_llm_client

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def ready(db: DbSession) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    vector = db.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar()
    return {"status": "ok", "database": "ok", "pgvector": vector or "missing"}


@router.get("/api/v1/llm/targets", response_model=list[ProviderStatus])
def llm_targets() -> list[ProviderStatus]:
    """Which provider and model each agent stage is configured to use."""
    client = get_llm_client()
    out = []
    for stage in Stage:
        provider, model = client.target(stage)
        out.append(ProviderStatus(stage=stage.value, provider=provider, model=model))
    return out
