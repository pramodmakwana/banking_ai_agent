"""Human review of agent-proposed actions (HR-2..HR-5, SEC-4).

Nothing the agent proposes runs until a person with the right role approves it.
High-risk actions, and any action on a high-risk case, need two different approvers
(four-eyes, ESC-005 2.1). Every decision is audited.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.db.models import (
    ActionStatus,
    ActorType,
    AgentRun,
    Case,
    CaseStatus,
    ProposedAction,
    ReviewerFeedback,
    User,
)
from app.tools.base import Actor
from app.tools.executor import ToolExecutor
from app.tools.registry import get_tool


class ReviewError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def needs_four_eyes(action: ProposedAction, case: Case) -> bool:
    return action.risk_level == "high" or case.risk_rating == "high"


def _actor(user: User) -> Actor:
    return Actor.user(str(user.id), user.role)


def _load(db: Session, action_id: uuid.UUID) -> tuple[ProposedAction, Case]:
    action = db.get(ProposedAction, action_id, with_for_update=True)
    if action is None:
        raise ReviewError("action not found", 404)
    case = db.get(Case, action.case_id)
    assert case is not None
    if action.status != ActionStatus.PROPOSED.value:
        raise ReviewError(f"action is already {action.status}", 409)
    return action, case


def edit(
    db: Session, action_id: uuid.UUID, user: User, arguments: dict[str, Any]
) -> ProposedAction:
    """Change the arguments before approval. Earlier approvals no longer count (HR-2)."""
    action, case = _load(db, action_id)
    tool = get_tool(action.tool_name)
    if tool is None:
        raise ReviewError("unknown tool")
    try:
        clean = tool.input_model.model_validate(arguments).model_dump(
            mode="json", exclude_none=True
        )
    except ValidationError as exc:
        err = exc.errors()[0]
        raise ReviewError(
            f"invalid arguments: {'.'.join(map(str, err['loc']))}: {err['msg']}", 422
        ) from exc
    before = action.edited_arguments or action.arguments
    action.edited_arguments = clean
    action.approvals = []
    audit.record(
        db,
        event_type="action.edited",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=case.id,
        run_id=action.run_id,
        payload={"action_id": str(action.id), "before": before, "after": clean},
    )
    db.flush()
    return action


def approve(
    db: Session,
    action_id: uuid.UUID,
    user: User,
    executor: ToolExecutor,
    *,
    reason: str | None = None,
) -> ProposedAction:
    action, case = _load(db, action_id)
    tool = get_tool(action.tool_name)
    if tool is None:
        raise ReviewError("unknown tool")
    if user.role not in tool.execute_roles:
        audit.record(
            db,
            event_type="action.approval_denied",
            actor_type=ActorType.USER,
            actor_id=str(user.id),
            case_id=case.id,
            run_id=action.run_id,
            payload={"action_id": str(action.id), "role": user.role, "tool": tool.name},
        )
        db.commit()
        raise ReviewError(
            f"role {user.role} may not approve {tool.name}; needs {', '.join(sorted(tool.execute_roles))}",
            403,
        )
    approvals = list(action.approvals or [])
    if any(a["user_id"] == str(user.id) for a in approvals):
        raise ReviewError("you already approved this action; a second person must approve it", 409)
    approvals.append(
        {"user_id": str(user.id), "role": user.role, "at": datetime.now(UTC).isoformat()}
    )
    action.approvals = approvals
    required = 2 if needs_four_eyes(action, case) else 1
    audit.record(
        db,
        event_type="action.approved",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=case.id,
        run_id=action.run_id,
        payload={
            "action_id": str(action.id),
            "tool": action.tool_name,
            "approval": len(approvals),
            "required": required,
            "reason": reason,
        },
    )
    if len(approvals) < required:
        db.flush()
        return action

    action.status = ActionStatus.APPROVED.value
    action.decided_by_id = user.id
    action.decided_at = datetime.now(UTC)
    action.decision_reason = reason
    db.flush()
    result = executor.execute_approved(action, _actor(user), case)
    action.result = {"status": result.status, "output": result.output, "error": result.error}
    if result.status == "ok":
        action.status = ActionStatus.EXECUTED.value
        action.executed_at = datetime.now(UTC)
    else:
        action.status = ActionStatus.FAILED.value
    audit.record(
        db,
        event_type=f"action.{action.status}",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=case.id,
        run_id=action.run_id,
        payload={"action_id": str(action.id), "tool": action.tool_name, "error": result.error},
    )
    db.flush()
    return action


def reject(db: Session, action_id: uuid.UUID, user: User, reason: str) -> ProposedAction:
    if not reason.strip():
        raise ReviewError("a reason is required to reject", 422)
    action, case = _load(db, action_id)
    action.status = ActionStatus.REJECTED.value
    action.decided_by_id = user.id
    action.decided_at = datetime.now(UTC)
    action.decision_reason = reason
    audit.record(
        db,
        event_type="action.rejected",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=case.id,
        run_id=action.run_id,
        payload={"action_id": str(action.id), "tool": action.tool_name, "reason": reason},
    )
    db.flush()
    return action


def escalate(db: Session, action_id: uuid.UUID, user: User, reason: str) -> ProposedAction:
    """Hand the action, and the case, to compliance (HR-2)."""
    action, case = _load(db, action_id)
    action.status = ActionStatus.ESCALATED.value
    action.decided_by_id = user.id
    action.decided_at = datetime.now(UTC)
    action.decision_reason = reason
    case.status = CaseStatus.ESCALATED.value
    audit.record(
        db,
        event_type="action.escalated",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=case.id,
        run_id=action.run_id,
        payload={"action_id": str(action.id), "tool": action.tool_name, "reason": reason},
    )
    db.flush()
    return action


def pending_for_run(db: Session, run_id: uuid.UUID) -> int:
    return len(
        db.scalars(
            select(ProposedAction.id).where(
                ProposedAction.run_id == run_id,
                ProposedAction.status == ActionStatus.PROPOSED.value,
            )
        ).all()
    )


def finish_run_if_done(db: Session, run: AgentRun, investigator_factory: Any) -> AgentRun:
    """When every proposed action has a decision, the graph runs execute and close."""
    if run.status != "awaiting_review" or pending_for_run(db, run.id):
        return run
    completed: AgentRun = investigator_factory(db).complete(run)
    return completed


def record_feedback(
    db: Session,
    case: Case,
    user: User,
    *,
    target: str,
    path: str,
    original_value: Any,
    corrected_value: Any,
    comment: str | None = None,
) -> ReviewerFeedback:
    """A reviewer's correction, kept as a candidate golden case (HR-4)."""
    fb = ReviewerFeedback(
        case_id=case.id,
        user_id=user.id,
        target=target,
        path=path,
        original_value=original_value,
        corrected_value=corrected_value,
        comment=comment,
    )
    db.add(fb)
    db.flush()
    audit.record(
        db,
        event_type="review.feedback",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=case.id,
        payload={"target": target, "path": path, "feedback_id": str(fb.id)},
    )
    return fb
