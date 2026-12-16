"""Reviewer decisions on proposed actions, notes and feedback (HR-2..HR-5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.agent.factory import build_investigator
from app.api.deps import Reviewer
from app.api.routes.runs import ActionOut, action_out
from app.db.models import AgentRun, Case, CaseNote, ProposedAction, ReviewerFeedback
from app.db.session import DbSession
from app.review import service
from app.tools.executor import ToolExecutor

router = APIRouter(prefix="/api/v1", tags=["review"])


class DecisionIn(BaseModel):
    reason: str | None = None


class EditIn(BaseModel):
    arguments: dict[str, Any]


class FeedbackIn(BaseModel):
    target: str  # decision | discrepancy | extracted_field | citation
    path: str
    original_value: Any = None
    corrected_value: Any = None
    comment: str | None = None


class FeedbackOut(FeedbackIn):
    id: uuid.UUID
    case_id: uuid.UUID
    user_id: uuid.UUID | None
    promoted_to_golden: bool
    created_at: datetime


class NoteOut(BaseModel):
    id: uuid.UUID
    author: str
    body: str
    created_at: datetime


def _finish(db: DbSession, action: ProposedAction) -> None:
    if action.run_id:
        run = db.get(AgentRun, action.run_id)
        if run is not None:
            service.finish_run_if_done(db, run, lambda d: build_investigator(d))


def _respond(db: DbSession, action: ProposedAction) -> ActionOut:
    _finish(db, action)
    db.commit()
    case = db.get(Case, action.case_id)
    assert case is not None
    return action_out(action, case)


def _guard(exc: service.ReviewError) -> HTTPException:
    return HTTPException(exc.status_code, str(exc))


@router.get("/cases/{case_id}/actions", response_model=list[ActionOut])
def list_actions(case_id: uuid.UUID, db: DbSession, user: Reviewer) -> list[ActionOut]:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    rows = db.scalars(
        select(ProposedAction)
        .where(ProposedAction.case_id == case_id)
        .order_by(ProposedAction.created_at)
    )
    return [action_out(a, case) for a in rows]


@router.post("/actions/{action_id}/approve", response_model=ActionOut)
def approve(action_id: uuid.UUID, body: DecisionIn, db: DbSession, user: Reviewer) -> ActionOut:
    try:
        action = service.approve(db, action_id, user, ToolExecutor(db), reason=body.reason)
    except service.ReviewError as exc:
        raise _guard(exc) from exc
    return _respond(db, action)


@router.patch("/actions/{action_id}", response_model=ActionOut)
def edit(action_id: uuid.UUID, body: EditIn, db: DbSession, user: Reviewer) -> ActionOut:
    try:
        action = service.edit(db, action_id, user, body.arguments)
    except service.ReviewError as exc:
        raise _guard(exc) from exc
    return _respond(db, action)


@router.post("/actions/{action_id}/reject", response_model=ActionOut)
def reject(action_id: uuid.UUID, body: DecisionIn, db: DbSession, user: Reviewer) -> ActionOut:
    try:
        action = service.reject(db, action_id, user, body.reason or "")
    except service.ReviewError as exc:
        raise _guard(exc) from exc
    return _respond(db, action)


@router.post("/actions/{action_id}/escalate", response_model=ActionOut)
def escalate(action_id: uuid.UUID, body: DecisionIn, db: DbSession, user: Reviewer) -> ActionOut:
    try:
        action = service.escalate(db, action_id, user, body.reason or "Escalated by reviewer")
    except service.ReviewError as exc:
        raise _guard(exc) from exc
    return _respond(db, action)


@router.get("/cases/{case_id}/notes", response_model=list[NoteOut])
def notes(case_id: uuid.UUID, db: DbSession, user: Reviewer) -> list[NoteOut]:
    rows = db.scalars(
        select(CaseNote).where(CaseNote.case_id == case_id).order_by(CaseNote.created_at)
    )
    return [NoteOut(id=n.id, author=n.author, body=n.body, created_at=n.created_at) for n in rows]


@router.post("/cases/{case_id}/feedback", response_model=FeedbackOut, status_code=201)
def feedback(case_id: uuid.UUID, body: FeedbackIn, db: DbSession, user: Reviewer) -> FeedbackOut:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    fb = service.record_feedback(db, case, user, **body.model_dump())
    db.commit()
    return FeedbackOut.model_validate(fb, from_attributes=True)


@router.get("/cases/{case_id}/feedback", response_model=list[FeedbackOut])
def list_feedback(case_id: uuid.UUID, db: DbSession, user: Reviewer) -> list[FeedbackOut]:
    rows = db.scalars(select(ReviewerFeedback).where(ReviewerFeedback.case_id == case_id))
    return [FeedbackOut.model_validate(f, from_attributes=True) for f in rows]
