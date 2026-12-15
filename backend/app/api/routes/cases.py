from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.schemas import AuditEventOut, CaseCreate, CaseOut
from app.audit import service as audit
from app.db.models import ActorType, Case
from app.db.session import DbSession

router = APIRouter(prefix="/api/v1/cases", tags=["cases"])


@router.get("", response_model=list[CaseOut])
def list_cases(db: DbSession, limit: int = 50) -> list[Case]:
    """Case queue (HR-1). Filters and sorting arrive with the MVP."""
    return list(db.scalars(select(Case).order_by(Case.created_at.desc()).limit(limit)))


@router.post("", response_model=CaseOut, status_code=status.HTTP_201_CREATED)
def create_case(body: CaseCreate, db: DbSession) -> Case:
    case = Case(**body.model_dump())
    db.add(case)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "case reference already exists") from exc
    audit.record(
        db,
        event_type="case.created",
        actor_type=ActorType.SYSTEM,
        case_id=case.id,
        payload={"reference": case.reference, "case_type": case.case_type},
    )
    db.commit()
    return case


@router.get("/{case_id}", response_model=CaseOut)
def get_case(case_id: uuid.UUID, db: DbSession) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "case not found")
    return case


@router.get("/{case_id}/audit", response_model=list[AuditEventOut])
def case_audit(case_id: uuid.UUID, db: DbSession) -> list[object]:
    """Audit trail timeline for a case (SEC-7)."""
    return list(audit.timeline(db, case_id))
