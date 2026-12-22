from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.db.models import CaseType

# An identifier such as NB-2026-0001. Rejecting everything else keeps script, SQL and path text
# out of a value that is shown, logged and searched all over the app (found by DAST).
Identifier = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=64)
]


class CaseCreate(BaseModel):
    reference: Identifier
    case_type: CaseType
    customer_ref: Identifier | None = None
    application_date: date | None = None
    application: dict[str, Any] = {}


class CaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    case_type: str
    status: str
    risk_rating: str | None
    customer_ref: str | None
    application_date: date | None
    application: dict[str, Any] = {}
    summary: str | None = None
    created_at: datetime
    updated_at: datetime


class AuditEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ts: datetime
    actor_type: str
    actor_id: str | None
    event_type: str
    trace_id: str | None
    payload: dict[str, Any]


class ProviderStatus(BaseModel):
    stage: str
    provider: str
    model: str
