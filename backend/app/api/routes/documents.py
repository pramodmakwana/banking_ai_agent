from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Case, Document
from app.db.session import DbSession
from app.documents.service import UploadRejected, ingest_upload
from app.documents.storage import get_storage
from app.llm import get_llm_client

router = APIRouter(prefix="/api/v1", tags=["documents"])
public_router = APIRouter(prefix="/api/v1", tags=["documents"])


class DocumentOut(BaseModel):
    id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    doc_type: str | None
    classification_confidence: float | None
    fields: dict[str, Any]
    validation: list[dict[str, Any]]
    warnings: list[str]
    method: str | None
    url: str


def _out(doc: Document) -> DocumentOut:
    data = doc.extracted_fields or {}
    return DocumentOut(
        id=doc.id,
        filename=doc.filename,
        mime_type=doc.mime_type,
        size_bytes=doc.size_bytes,
        doc_type=doc.doc_type,
        classification_confidence=doc.classification_confidence,
        fields=data.get("fields", {}),
        validation=doc.validation or [],
        warnings=data.get("warnings", []),
        method=data.get("method"),
        url=get_storage().url(doc.storage_key),
    )


@router.post("/cases/{case_id}/documents", response_model=DocumentOut, status_code=201)
async def upload(case_id: uuid.UUID, file: UploadFile, db: DbSession) -> DocumentOut:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "case not found")
    s = get_settings()
    data = await file.read(s.max_upload_bytes + 1)
    try:
        doc = ingest_upload(
            db,
            case,
            filename=file.filename or "upload",
            data=data,
            mime_type=file.content_type or "application/octet-stream",
            max_bytes=s.max_upload_bytes,
            method=s.document_method,
            llm=get_llm_client(),
        )
    except UploadRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    db.commit()
    return _out(doc)


@router.get("/cases/{case_id}/documents", response_model=list[DocumentOut])
def list_documents(case_id: uuid.UUID, db: DbSession) -> list[DocumentOut]:
    docs = db.scalars(
        select(Document).where(Document.case_id == case_id).order_by(Document.created_at)
    )
    return [_out(d) for d in docs]


@public_router.get("/documents/raw/{key:path}")
def raw(key: str, t: str = "") -> Response:
    """Local-storage download behind a short-lived signed link, like S3 presigned URLs."""
    from app.core.security import InvalidToken, decode_token

    if ".." in key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "bad key")
    try:
        if decode_token(t).get("key") != key:
            raise InvalidToken("wrong key")
    except InvalidToken as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "link expired or invalid") from exc
    try:
        data = get_storage().get(key)
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from exc
    media = "application/pdf" if key.endswith(".pdf") else "application/octet-stream"
    return Response(data, media_type=media)
