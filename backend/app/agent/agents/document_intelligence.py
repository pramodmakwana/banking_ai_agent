"""Document Intelligence agent: classify, extract and validate each document (DI-*)."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select

from app.agent.runtime import Runtime
from app.agent.state import InvestigationState
from app.db.models import Document
from app.documents.service import analyze, stored_analysis


def extract(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    docs = list(
        rt.db.scalars(
            select(Document).where(Document.case_id == rt.case.id).order_by(Document.created_at)
        )
    )
    app_date = date.fromisoformat(state.application_date) if state.application_date else None
    out = []
    for doc in docs:
        stored = stored_analysis(doc)
        method = state.config.extraction_method
        pages = (doc.extracted_fields or {}).get("pages", [])
        # Re-analyse when the configured method differs from how the upload was processed.
        if pages and not stored.method.startswith(method):
            analysis = analyze(
                pages, method=method, llm=rt.llm, application_date=app_date, vault=rt.vault(state)
            )
        else:
            analysis = stored
        out.append(
            {
                "id": str(doc.id),
                "filename": doc.filename,
                "doc_type": analysis.classification.doc_type.value,
                "classification_confidence": analysis.classification.confidence,
                "fields": {k: f.model_dump() for k, f in analysis.fields.items()},
                "validation": [v.model_dump() for v in analysis.validation],
                "warnings": analysis.warnings,
                "method": analysis.method,
            }
        )
    return {"documents": out}
