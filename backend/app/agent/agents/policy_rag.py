"""Policy & RAG agent: find the governing policy for every finding, with citations (RAG-*)."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.agent.runtime import Runtime
from app.agent.state import InvestigationState
from app.rag.search import SearchConfig

BASELINE_QUERY = "identity verification requirements name date of birth address match"


def retrieve(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    queries = [d.policy_hint for d in state.discrepancies if d.policy_hint]
    if not queries:
        queries = [BASELINE_QUERY]
    cfg = SearchConfig(
        k=state.config.rag_k,
        use_vector=state.config.rag_use_vector,
        min_similarity=state.config.rag_min_similarity,
        as_of=date.fromisoformat(state.application_date) if state.application_date else None,
    )
    seen: dict[str, dict[str, Any]] = {}
    not_found: list[str] = []
    for q in dict.fromkeys(queries):
        result = rt.search.search(q, cfg)
        if not result.found:
            not_found.append(q)  # RAG-5: say so rather than guess
            continue
        for p in result.passages[:3]:
            seen.setdefault(p.citation, p.model_dump())
    return {"passages": list(seen.values()), "policy_not_found": not_found}
