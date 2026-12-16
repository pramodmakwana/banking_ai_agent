from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import case, select
from sqlalchemy.exc import IntegrityError

from app.api.schemas import AuditEventOut, CaseCreate, CaseOut
from app.audit import service as audit
from app.db.models import ActorType, Case
from app.db.session import DbSession

router = APIRouter(prefix="/api/v1/cases", tags=["cases"])


@router.get("", response_model=list[CaseOut])
def list_cases(
    db: DbSession,
    status_: str | None = Query(None, alias="status"),
    case_type: str | None = None,
    risk: str | None = None,
    q: str | None = None,
    include_eval: bool = False,
    limit: int = Query(100, le=500),
) -> list[Case]:
    """Case queue (HR-1): filter by status, type and risk; riskiest and oldest first.

    Cases created by evaluation runs (references starting EVAL- or HIST-) are hidden unless
    include_eval is set, so they never crowd the reviewers' real queue.
    """
    stmt = select(Case)
    if not include_eval:
        stmt = stmt.where(~Case.reference.startswith("EVAL-"), ~Case.reference.startswith("HIST-"))
    if status_:
        stmt = stmt.where(Case.status.in_(status_.split(",")))
    if case_type:
        stmt = stmt.where(Case.case_type == case_type)
    if risk:
        stmt = stmt.where(Case.risk_rating.in_(risk.split(",")))
    if q:
        stmt = stmt.where(Case.reference.ilike(f"%{q}%"))
    risk_order = case(
        (Case.risk_rating == "high", 0),
        (Case.risk_rating == "medium", 1),
        (Case.risk_rating == "low", 2),
        else_=3,
    )
    stmt = stmt.order_by(risk_order, Case.created_at.asc()).limit(limit)
    return list(db.scalars(stmt))


@router.post("", response_model=CaseOut, status_code=status.HTTP_201_CREATED)
def create_case(body: CaseCreate, db: DbSession) -> Case:
    new = Case(**body.model_dump())
    db.add(new)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "case reference already exists") from exc
    audit.record(
        db,
        event_type="case.created",
        actor_type=ActorType.SYSTEM,
        case_id=new.id,
        payload={"reference": new.reference, "case_type": new.case_type},
    )
    db.commit()
    return new


@router.get("/{case_id}", response_model=CaseOut)
def get_case(case_id: uuid.UUID, db: DbSession) -> Case:
    found = db.get(Case, case_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "case not found")
    return found


@router.get("/{case_id}/audit", response_model=list[AuditEventOut])
def case_audit(case_id: uuid.UUID, db: DbSession) -> list[object]:
    """Audit trail timeline for a case (SEC-7)."""
    return list(audit.timeline(db, case_id))
