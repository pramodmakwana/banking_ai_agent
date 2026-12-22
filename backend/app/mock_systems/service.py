from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import uuid
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import check_service_token, service_token
from app.db.models import (
    IdempotencyRecord,
    MockCoreAccount,
    MockCrmCustomer,
    MockDocumentRequest,
    MockEmail,
    MockRegistryCompany,
    MockTicket,
)
from app.db.session import DbSession


async def chaos(request: Request) -> None:
    """Inject latency and failures (AX-6). ``X-Mock-Fail: 503|timeout`` forces one."""
    settings = get_settings()
    forced = request.headers.get("x-mock-fail")
    if settings.mock_latency_ms:
        await asyncio.sleep(settings.mock_latency_ms / 1000)
    if forced == "timeout" or (not forced and random.random() < settings.mock_failure_rate / 2):
        await asyncio.sleep(settings.tool_timeout_seconds + 1)
    if forced == "503" or (not forced and random.random() < settings.mock_failure_rate / 2):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "upstream temporarily unavailable")


SERVICE = "mock-systems"
SERVICE_TOKEN_HEADER = "X-Service-Token"


def require_service_token(
    token: Annotated[str | None, Header(alias=SERVICE_TOKEN_HEADER)] = None,
) -> None:
    """Only the tool executor may call the bank systems, so nobody can skip human
    approval and the audit log by calling them directly (TM-01, SEC-4)."""
    if not check_service_token(SERVICE, token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "service token required")


def service_headers() -> dict[str, str]:
    return {SERVICE_TOKEN_HEADER: service_token(SERVICE)}


router = APIRouter(
    prefix="/mock",
    tags=["mock systems"],
    dependencies=[Depends(require_service_token), Depends(chaos)],
)
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


# ---------------- schemas ----------------


class CrmCustomer(BaseModel):
    customer_id: str
    full_name: str
    date_of_birth: date | None
    address: str | None
    email: str | None
    phone: str | None
    kyc_status: str
    segment: str
    version: int


class CrmUpdate(BaseModel):
    full_name: str | None = None
    date_of_birth: date | None = None
    address: str | None = None
    kyc_status: str | None = Field(default=None, pattern="^(pending|verified|failed|on_hold)$")
    expected_version: int | None = None


class CoreStatus(BaseModel):
    customer_id: str
    accounts: list[dict[str, Any]]
    has_blocked_account: bool


class DocumentRequestIn(BaseModel):
    customer_id: str
    case_reference: str | None = None
    items: list[str] = Field(min_length=1, max_length=10)
    message: str = Field(min_length=10, max_length=4000)
    due_in_days: int = Field(default=30, ge=1, le=60)


class DocumentRequestOut(BaseModel):
    request_id: str
    customer_id: str
    items: list[str]
    due_date: date
    status: str


# ---------------- idempotency (AX-5) ----------------


def _idempotent(
    db: DbSession, key: str | None, operation: str, payload: dict[str, Any]
) -> IdempotencyRecord | None:
    if not key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Idempotency-Key header is required")
    record = db.get(IdempotencyRecord, key)
    if record is None:
        return None
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    if record.request_hash != digest or record.operation != operation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Idempotency-Key reused with a different request"
        )
    return record


def _remember(
    db: DbSession, key: str, operation: str, payload: dict[str, Any], response: dict[str, Any]
) -> None:
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    db.add(
        IdempotencyRecord(
            key=key, operation=operation, request_hash=digest, status_code=200, response=response
        )
    )


# ---------------- CRM ----------------


@router.get("/crm/customers/{customer_id}", response_model=CrmCustomer)
def crm_get(customer_id: str, db: DbSession) -> MockCrmCustomer:
    customer = db.get(MockCrmCustomer, customer_id)
    if customer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "customer not found")
    return customer


@router.patch("/crm/customers/{customer_id}", response_model=CrmCustomer)
def crm_update(
    customer_id: str, body: CrmUpdate, db: DbSession, idempotency_key: IdemKey = None
) -> Any:
    payload = {"customer_id": customer_id, **body.model_dump(mode="json")}
    if (prior := _idempotent(db, idempotency_key, "crm.update", payload)) is not None:
        return prior.response
    customer = db.get(MockCrmCustomer, customer_id)
    if customer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "customer not found")
    if body.expected_version is not None and body.expected_version != customer.version:
        raise HTTPException(status.HTTP_409_CONFLICT, "record changed since it was read")
    for field in ("full_name", "date_of_birth", "address", "kyc_status"):
        value = getattr(body, field)
        if value is not None:
            setattr(customer, field, value)
    customer.version += 1
    db.flush()
    response = jsonable_encoder(CrmCustomer.model_validate(customer, from_attributes=True))
    assert idempotency_key is not None
    _remember(db, idempotency_key, "crm.update", payload, response)
    db.commit()
    return response


# ---------------- core banking ----------------


@router.get("/core-banking/customers/{customer_id}/status", response_model=CoreStatus)
def core_status(customer_id: str, db: DbSession) -> CoreStatus:
    accounts = list(
        db.scalars(select(MockCoreAccount).where(MockCoreAccount.customer_id == customer_id))
    )
    return CoreStatus(
        customer_id=customer_id,
        accounts=[
            {
                "account_id": a.account_id,
                "product": a.product,
                "status": a.status,
                "opened_at": a.opened_at,
            }
            for a in accounts
        ],
        has_blocked_account=any(a.status == "blocked" for a in accounts),
    )


# ---------------- document requests ----------------


@router.post("/document-requests", response_model=DocumentRequestOut)
def send_document_request(
    body: DocumentRequestIn, db: DbSession, idempotency_key: IdemKey = None
) -> Any:
    payload = body.model_dump(mode="json")
    if (prior := _idempotent(db, idempotency_key, "document_request.send", payload)) is not None:
        return prior.response
    if db.get(MockCrmCustomer, body.customer_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "customer not found")
    req = MockDocumentRequest(
        request_id=f"DR-{uuid.uuid4().hex[:10].upper()}",
        customer_id=body.customer_id,
        case_reference=body.case_reference,
        items=body.items,
        message=body.message,
        due_date=date.today() + timedelta(days=body.due_in_days),
    )
    db.add(req)
    db.flush()
    response = jsonable_encoder(
        DocumentRequestOut(
            request_id=req.request_id,
            customer_id=req.customer_id,
            items=req.items,
            due_date=req.due_date or date.today(),
            status=req.status,
        )
    )
    assert idempotency_key is not None
    _remember(db, idempotency_key, "document_request.send", payload, response)
    db.commit()
    return response


@router.get("/document-requests", response_model=list[DocumentRequestOut])
def list_document_requests(customer_id: str, db: DbSession) -> list[DocumentRequestOut]:
    rows = db.scalars(
        select(MockDocumentRequest).where(MockDocumentRequest.customer_id == customer_id)
    )
    return [
        DocumentRequestOut(
            request_id=r.request_id,
            customer_id=r.customer_id,
            items=r.items,
            due_date=r.due_date or date.today(),
            status=r.status,
        )
        for r in rows
    ]


# ---------------- tickets and customer email (Action & Integration agent) ----------------


class TicketIn(BaseModel):
    queue: str = Field(pattern="^(compliance|operations|fraud)$")
    title: str = Field(min_length=5, max_length=200)
    body: str = Field(min_length=5, max_length=4000)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    case_reference: str | None = None


class TicketOut(BaseModel):
    ticket_id: str
    queue: str
    title: str
    priority: str
    status: str
    case_reference: str | None


@router.post("/tickets", response_model=TicketOut)
def create_ticket(body: TicketIn, db: DbSession, idempotency_key: IdemKey = None) -> Any:
    payload = body.model_dump(mode="json")
    if (prior := _idempotent(db, idempotency_key, "ticket.create", payload)) is not None:
        return prior.response
    t = MockTicket(ticket_id=f"TK-{uuid.uuid4().hex[:8].upper()}", **payload)
    db.add(t)
    db.flush()
    response = jsonable_encoder(
        TicketOut(
            ticket_id=t.ticket_id,
            queue=t.queue,
            title=t.title,
            priority=t.priority,
            status=t.status or "open",
            case_reference=t.case_reference,
        )
    )
    assert idempotency_key is not None
    _remember(db, idempotency_key, "ticket.create", payload, response)
    db.commit()
    return response


@router.get("/tickets", response_model=list[TicketOut])
def list_tickets(db: DbSession, case_reference: str | None = None) -> list[TicketOut]:
    stmt = select(MockTicket)
    if case_reference:
        stmt = stmt.where(MockTicket.case_reference == case_reference)
    return [
        TicketOut(
            ticket_id=t.ticket_id,
            queue=t.queue,
            title=t.title,
            priority=t.priority,
            status=t.status,
            case_reference=t.case_reference,
        )
        for t in db.scalars(stmt)
    ]


class EmailIn(BaseModel):
    customer_id: str
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=10, max_length=8000)
    case_reference: str | None = None


class EmailOut(BaseModel):
    email_id: str
    customer_id: str
    subject: str
    status: str = "queued"


@router.post("/emails", response_model=EmailOut)
def send_email(body: EmailIn, db: DbSession, idempotency_key: IdemKey = None) -> Any:
    payload = body.model_dump(mode="json")
    if (prior := _idempotent(db, idempotency_key, "email.send_customer", payload)) is not None:
        return prior.response
    if db.get(MockCrmCustomer, body.customer_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "customer not found")
    e = MockEmail(email_id=f"EM-{uuid.uuid4().hex[:8].upper()}", **payload)
    db.add(e)
    db.flush()
    response = jsonable_encoder(
        EmailOut(email_id=e.email_id, customer_id=e.customer_id, subject=e.subject)
    )
    assert idempotency_key is not None
    _remember(db, idempotency_key, "email.send_customer", payload, response)
    db.commit()
    return response


# ---------------- company registry (Phase 3, KYC-004) ----------------


class RegistryCompany(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    company_number: str
    name: str
    status: str
    incorporated_on: date | None = None
    registered_address: str | None = None
    shareholders: list[dict[str, Any]]
    officers: list[dict[str, Any]]


@router.get("/registry/companies/{company_number}", response_model=RegistryCompany)
def registry_get(company_number: str, db: DbSession) -> MockRegistryCompany:
    company = db.get(MockRegistryCompany, company_number)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "company not found")
    return company


# ---------------- sanctions and PEP screening (Phase 2, SAN-007) ----------------

_SANCTIONS_FILE = Path(__file__).resolve().parents[3] / "data" / "sanctions" / "list.json"


# Legal-form words carry no identity: "Northby Cycles Ltd" must not match "OTH Ltd".
_LEGAL_FORMS = {"ltd", "limited", "plc", "llp", "llc", "inc", "sa", "gmbh", "bv", "co", "company"}


def _norm(name: str) -> str:
    words = re.sub(r"[^a-z ]", " ", name.lower()).split()
    kept = [w for w in words if w not in _LEGAL_FORMS]
    return " ".join(kept or words)


def _similarity(a: str, b: str) -> float:
    """Token-aligned similarity: each name part of the shorter name is matched to its most
    similar part of the other name, and the scores are averaged. A shared surname alone
    is not enough ("Bram Hale" against "Rafe Hale" scores about 0.6)."""
    ta, tb = _norm(a).split(), _norm(b).split()
    if not ta or not tb:
        return 0.0
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    scores = [max(SequenceMatcher(None, t, u).ratio() for u in long_) for t in short]
    return sum(scores) / len(scores)


class ScreeningHit(BaseModel):
    entry_id: str
    list: str
    name: str
    matched_on: str
    name_score: float
    dob_match: bool | None
    strength: str  # weak | strong
    position: str | None = None


class ScreeningResult(BaseModel):
    screened_name: str
    list_version: str
    hits: list[ScreeningHit]


@router.get("/sanctions/screen", response_model=ScreeningResult)
def screen(
    full_name: str, date_of_birth: date | None = None, threshold: float = 0.8
) -> ScreeningResult:
    data = json.loads(_SANCTIONS_FILE.read_text())
    hits = []
    for entry in data["entries"]:
        best_name, best = entry["name"], 0.0
        for candidate in [entry["name"], *entry.get("aliases", [])]:
            score = _similarity(full_name, candidate)
            if score > best:
                best_name, best = candidate, score
        if best < threshold:
            continue
        dob_match = None
        if date_of_birth and entry.get("date_of_birth"):
            dob_match = str(date_of_birth) == entry["date_of_birth"]
        hits.append(
            ScreeningHit(
                entry_id=entry["entry_id"],
                list=entry["list"],
                name=entry["name"],
                matched_on=best_name,
                name_score=round(best, 3),
                dob_match=dob_match,
                strength="strong" if dob_match else "weak",
                position=entry.get("position"),
            )
        )
    return ScreeningResult(screened_name=full_name, list_version=data["version"], hits=hits)
