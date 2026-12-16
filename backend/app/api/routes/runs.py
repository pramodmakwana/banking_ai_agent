"""Start, inspect and replay agent runs (AG-1, AG-6, ES-4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.factory import build_investigator, default_agent_config
from app.agent.graph import NODES
from app.api.deps import Reviewer
from app.core.config import get_settings
from app.db.models import (
    AgentRun,
    Case,
    CaseStatus,
    GraphCheckpoint,
    ProposedAction,
    ToolCallRecord,
)
from app.db.session import DbSession

router = APIRouter(prefix="/api/v1", tags=["agent"])


class RunStart(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict, description="AgentConfig overrides")


class ReplayIn(BaseModel):
    from_node: str
    config: dict[str, Any] = Field(default_factory=dict)


class RunOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    status: str
    trace_id: str | None
    config: dict[str, Any]
    replay_of_id: uuid.UUID | None
    replay_from_node: str | None
    started_at: datetime
    finished_at: datetime | None
    steps: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    recommendation: dict[str, Any] | None
    error: str | None


class StepOut(BaseModel):
    step: int
    node: str
    created_at: datetime
    status: str
    errors: list[str]


class ToolCallOut(BaseModel):
    id: uuid.UUID
    step: int
    tool_name: str
    kind: str
    arguments: dict[str, Any]
    response: dict[str, Any] | None
    status: str
    error: str | None
    latency_ms: float
    created_at: datetime


class ActionOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    run_id: uuid.UUID | None
    tool_name: str
    arguments: dict[str, Any]
    edited_arguments: dict[str, Any] | None
    rationale: str | None
    risk_level: str
    status: str
    approvals: list[dict[str, Any]]
    approvals_required: int
    decision_reason: str | None
    decided_at: datetime | None
    executed_at: datetime | None
    result: dict[str, Any] | None


class RunDetail(RunOut):
    trace: list[StepOut]
    tool_calls: list[ToolCallOut]
    actions: list[ActionOut]


def run_out(run: AgentRun) -> RunOut:
    return RunOut.model_validate(run, from_attributes=True)


def action_out(a: ProposedAction, case: Case) -> ActionOut:
    from app.review.service import needs_four_eyes

    return ActionOut(
        id=a.id,
        case_id=a.case_id,
        run_id=a.run_id,
        tool_name=a.tool_name,
        arguments=a.arguments,
        edited_arguments=a.edited_arguments,
        rationale=a.rationale,
        risk_level=a.risk_level,
        status=a.status,
        approvals=a.approvals or [],
        approvals_required=2 if needs_four_eyes(a, case) else 1,
        decision_reason=a.decision_reason,
        decided_at=a.decided_at,
        executed_at=a.executed_at,
        result=a.result,
    )


def _case(db: DbSession, case_id: uuid.UUID) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "case not found")
    return case


def _run(db: DbSession, run_id: uuid.UUID) -> AgentRun:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return run


@router.post("/cases/{case_id}/runs", response_model=RunOut, status_code=201)
def start_run(case_id: uuid.UUID, body: RunStart, db: DbSession, user: Reviewer) -> RunOut:
    """Investigate a case. Runs inline by default; with ``WORKER_MODE=celery`` the run is
    queued (status ``queued``) and the worker executes it."""
    case = _case(db, case_id)
    if case.status in (
        CaseStatus.APPROVED.value,
        CaseStatus.REJECTED.value,
        CaseStatus.CLOSED.value,
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, f"case is {case.status}")
    try:
        cfg = default_agent_config(body.config)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    investigator = build_investigator(db, cfg)
    if get_settings().worker_mode == "celery":
        run = investigator.enqueue(case)
        db.commit()
        from app.worker import investigate

        investigate.delay(str(run.id))
    else:
        run = investigator.start(case)
        db.commit()
    return run_out(run)


@router.get("/cases/{case_id}/runs", response_model=list[RunOut])
def list_runs(case_id: uuid.UUID, db: DbSession, user: Reviewer) -> list[RunOut]:
    runs = db.scalars(
        select(AgentRun).where(AgentRun.case_id == case_id).order_by(AgentRun.started_at.desc())
    )
    return [run_out(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: uuid.UUID, db: DbSession, user: Reviewer) -> RunDetail:
    run = _run(db, run_id)
    case = _case(db, run.case_id)
    checkpoints = db.scalars(
        select(GraphCheckpoint)
        .where(GraphCheckpoint.run_id == run.id)
        .order_by(GraphCheckpoint.step)
    )
    calls = db.scalars(
        select(ToolCallRecord)
        .where(ToolCallRecord.run_id == run.id)
        .order_by(ToolCallRecord.created_at)
    )
    actions = db.scalars(
        select(ProposedAction)
        .where(ProposedAction.run_id == run.id)
        .order_by(ProposedAction.created_at)
    )
    return RunDetail(
        **run_out(run).model_dump(),
        trace=[
            StepOut(
                step=c.step,
                node=c.node,
                created_at=c.created_at,
                status=c.state.get("status", ""),
                errors=c.state.get("errors", []),
            )
            for c in checkpoints
        ],
        tool_calls=[ToolCallOut.model_validate(c, from_attributes=True) for c in calls],
        actions=[action_out(a, case) for a in actions],
    )


@router.get("/runs/{run_id}/state/{step}")
def run_state(run_id: uuid.UUID, step: int, db: DbSession, user: Reviewer) -> dict[str, Any]:
    """The full graph state after one step, for debugging and replay (ES-4)."""
    cp = db.scalar(
        select(GraphCheckpoint).where(
            GraphCheckpoint.run_id == run_id, GraphCheckpoint.step == step
        )
    )
    if cp is None:
        raise HTTPException(404, "no such step")
    return {"step": cp.step, "node": cp.node, "state": cp.state}


@router.post("/runs/{run_id}/replay", response_model=RunOut, status_code=201)
def replay(run_id: uuid.UUID, body: ReplayIn, db: DbSession, user: Reviewer) -> RunOut:
    """Re-run from any node with a different model or prompt, reusing earlier steps."""
    source = _run(db, run_id)
    if body.from_node not in NODES:
        raise HTTPException(422, f"from_node must be one of {NODES}")
    cfg = default_agent_config(
        {**{k: v for k, v in source.config.items() if k != "usage_by_stage"}, **body.config}
    )
    try:
        run = build_investigator(db, cfg).replay(source, body.from_node)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return run_out(run)
