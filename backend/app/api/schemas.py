from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.db.models import CaseType


class CaseCreate(BaseModel):
    reference: str
    case_type: CaseType
    customer_ref: str | None = None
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
