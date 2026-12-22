"""Document pipeline: store, read, classify, extract, validate, persist (DI-1..DI-5)."""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import date

from sqlalchemy.orm import Session

from app.audit import service as audit
from app.db.models import ActorType, Case, Document
from app.documents import extract
from app.documents.schemas import DocType, DocumentAnalysis
from app.documents.storage import Storage, get_storage
from app.documents.validate import validate_fields
from app.llm.client import LLMClient, StructuredOutputError
from app.llm.providers.base import ProviderError, ProviderRefusal
from app.security.pii import PiiVault

log = logging.getLogger(__name__)

ALLOWED_TYPES = {"application/pdf", "image/png", "image/jpeg", "text/plain"}


class UploadRejected(ValueError):
    pass


def safe_filename(name: str) -> str:
    """The last path segment with only harmless characters, so an uploaded name can never
    choose where the file is stored (TM-04)."""
    base = re.split(r"[\\/]", name)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(". ")
    return cleaned[-120:] or "upload"


def analyze(
    pages: list[str],
    *,
    method: str = "rules",
    llm: LLMClient | None = None,
    application_date: date | None = None,
    vault: PiiVault | None = None,
) -> DocumentAnalysis:
    warnings = [f"possible prompt injection: {s}" for s in extract.injection_signals(pages)]
    used = method
    if method == "llm" and llm is not None:
        try:
            classification = extract.classify_llm(llm, pages, vault)
            fields, extra = extract.extract_llm(llm, pages, classification.doc_type, vault)
            warnings += extra
        except (StructuredOutputError, ProviderError, ProviderRefusal) as exc:
            log.warning(
                "llm extraction failed (%s), using rules",
                type(exc).__name__,
                extra={"error": str(exc)},
            )
            warnings.append(f"model extraction failed ({type(exc).__name__}); used rules")
            used = "rules_fallback"
            classification = extract.classify_rules(pages)
            fields = extract.extract_rules(pages, classification.doc_type)
    else:
        used = "rules"
        classification = extract.classify_rules(pages)
        fields = extract.extract_rules(pages, classification.doc_type)

    values = {k: f.value for k, f in fields.items() if f.value}
    validation = validate_fields(classification.doc_type, values, application_date)
    return DocumentAnalysis(
        classification=classification,
        fields=fields,
        validation=validation,
        method=used,
        warnings=warnings,
    )


def ingest_upload(
    db: Session,
    case: Case,
    *,
    filename: str,
    data: bytes,
    mime_type: str,
    max_bytes: int,
    method: str,
    llm: LLMClient | None,
    storage: Storage | None = None,
    vault: PiiVault | None = None,
) -> Document:
    if mime_type not in ALLOWED_TYPES:
        raise UploadRejected(f"unsupported file type {mime_type}")
    if len(data) > max_bytes:
        raise UploadRejected(f"file is larger than {max_bytes // (1024 * 1024)} MB")
    filename = safe_filename(filename)
    sha = hashlib.sha256(data).hexdigest()
    key = f"cases/{case.id}/{uuid.uuid4().hex}-{filename}"
    (storage or get_storage()).put(key, data, mime_type)

    from app.core.config import get_settings

    use_vision = method == "llm" and get_settings().vision_enabled
    pages, text_source = extract.document_text(data, mime_type, llm=llm, use_vision=use_vision)
    analysis = analyze(
        pages, method=method, llm=llm, application_date=case.application_date, vault=vault
    )
    doc = Document(
        case_id=case.id,
        filename=filename,
        mime_type=mime_type,
        size_bytes=len(data),
        sha256=sha,
        storage_key=key,
        doc_type=analysis.classification.doc_type.value,
        classification_confidence=analysis.classification.confidence,
        extracted_fields={
            "method": analysis.method,
            "text_source": text_source,
            "warnings": analysis.warnings
            + (
                []
                if text_source != "none"
                else ["no readable text: scan too poor or OCR unavailable"]
            ),
            "fields": {k: f.model_dump() for k, f in analysis.fields.items()},
            "pages": pages,
        },
        validation=[v.model_dump() for v in analysis.validation],
    )
    db.add(doc)
    db.flush()
    audit.record(
        db,
        event_type="document.processed",
        actor_type=ActorType.SYSTEM,
        case_id=case.id,
        payload={
            "document_id": str(doc.id),
            "doc_type": doc.doc_type,
            "method": analysis.method,
            "text_source": text_source,
            "failed_rules": [v.rule for v in analysis.validation if not v.passed],
            "warnings": len(analysis.warnings),
        },
    )
    return doc


def stored_analysis(doc: Document) -> DocumentAnalysis:
    from app.documents.schemas import Classification, ExtractedField, ValidationIssue

    data = doc.extracted_fields or {}
    return DocumentAnalysis(
        classification=Classification(
            doc_type=DocType(doc.doc_type or "other"),
            confidence=doc.classification_confidence or 0.0,
        ),
        fields={k: ExtractedField.model_validate(v) for k, v in data.get("fields", {}).items()},
        validation=[ValidationIssue.model_validate(v) for v in doc.validation or []],
        method=data.get("method", "unknown"),
        warnings=data.get("warnings", []),
    )
