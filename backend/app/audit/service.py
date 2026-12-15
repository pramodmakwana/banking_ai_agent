"""Append-only audit trail (SEC-6). Payloads are scrubbed of PII before storage."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import trace_id_var
from app.db.models import ActorType, AuditEvent
from app.security.pii import scrub_text


def _scrub(payload: dict[str, Any]) -> dict[str, Any]:
    scrubbed: dict[str, Any] = json.loads(scrub_text(json.dumps(payload, default=str)))
    return scrubbed


def record(
    db: Session,
    *,
    event_type: str,
    actor_type: ActorType,
    actor_id: str | None = None,
    case_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        event_type=event_type,
        actor_type=actor_type.value,
        actor_id=actor_id,
        case_id=case_id,
        run_id=run_id,
        trace_id=trace_id_var.get(),
        payload=_scrub(payload or {}),
    )
    db.add(event)
    db.flush()
    return event


def timeline(db: Session, case_id: uuid.UUID) -> list[AuditEvent]:
    """Events for one case in order (SEC-7)."""
    stmt = select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.id)
    return list(db.scalars(stmt))
