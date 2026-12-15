"""The tools the agent and reviewers can use. Same definitions back the MCP server."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db.models import CaseNote, CaseStatus, Document
from app.tools.base import Tool, ToolContext, ToolError

# ---------------- HTTP helper with error mapping (NF-11, AX-6) ----------------


def _call(ctx: ToolContext, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    headers = kwargs.pop("headers", {})
    if ctx.idempotency_key:
        headers["Idempotency-Key"] = ctx.idempotency_key
    try:
        resp = ctx.http.request(method, path, headers=headers, **kwargs)
    except httpx.TimeoutException as exc:
        raise ToolError(f"{path} timed out", retryable=True) from exc
    except httpx.TransportError as exc:
        raise ToolError(f"{path} unreachable: {exc}", retryable=True) from exc
    if resp.status_code >= 500:
        raise ToolError(
            f"{path} returned {resp.status_code}", retryable=True, status_code=resp.status_code
        )
    if resp.status_code >= 400:
        detail = (
            resp.json().get("detail")
            if resp.headers.get("content-type", "").startswith("application/json")
            else resp.text
        )
        raise ToolError(
            f"{path} returned {resp.status_code}: {detail}", status_code=resp.status_code
        )
    data: dict[str, Any] = resp.json()
    return data


def _case_ref(ctx: ToolContext) -> str | None:
    return ctx.case.reference if ctx.case else None


# ---------------- inputs ----------------


class CustomerRef(BaseModel):
    customer_id: str = Field(pattern=r"^C-\d{3,10}$", description="CRM customer ID, e.g. C-10001")


class CrmUpdateIn(CustomerRef):
    full_name: str | None = Field(default=None, max_length=200)
    date_of_birth: date | None = None
    address: str | None = Field(default=None, max_length=500)
    kyc_status: Literal["pending", "verified", "failed", "on_hold"] | None = None
    expected_version: int | None = Field(default=None, description="CRM record version you read")


class DocumentRequestIn(CustomerRef):
    items: list[str] = Field(min_length=1, max_length=10, description="Each document needed")
    message: str = Field(min_length=10, max_length=4000, description="Plain-language reason")


class NoteIn(BaseModel):
    body: str = Field(min_length=5, max_length=4000)


class StatusIn(BaseModel):
    status: Literal["on_hold", "escalated", "awaiting_review", "approved", "rejected", "closed"]
    reason: str = Field(min_length=5, max_length=1000)


class TicketCreateIn(BaseModel):
    queue: Literal["compliance", "operations", "fraud"] = Field(
        description="Work queue to route to"
    )
    title: str = Field(min_length=5, max_length=200)
    body: str = Field(
        min_length=5, max_length=4000, description="What the team must look at and why"
    )
    priority: Literal["low", "normal", "high"] = "normal"


class EmailIn(CustomerRef):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=10, max_length=8000)


class NoInput(BaseModel):
    pass


class PolicySearchIn(BaseModel):
    query: str = Field(min_length=3, max_length=500)


class ScreenIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    date_of_birth: date | None = None
    nationality: str | None = None


# ---------------- handlers ----------------


def crm_get_customer(ctx: ToolContext, args: CustomerRef) -> dict[str, Any]:
    return _call(ctx, "GET", f"/crm/customers/{args.customer_id}")


class CompanyRef(BaseModel):
    company_number: str = Field(pattern=r"^[A-Za-z0-9-]{2,32}$")


def registry_get_company(ctx: ToolContext, args: CompanyRef) -> dict[str, Any]:
    return _call(ctx, "GET", f"/registry/companies/{args.company_number}")


def crm_update_customer(ctx: ToolContext, args: CrmUpdateIn) -> dict[str, Any]:
    body = args.model_dump(mode="json", exclude={"customer_id"}, exclude_none=True)
    return _call(ctx, "PATCH", f"/crm/customers/{args.customer_id}", json=body)


def core_get_status(ctx: ToolContext, args: CustomerRef) -> dict[str, Any]:
    return _call(ctx, "GET", f"/core-banking/customers/{args.customer_id}/status")


def send_document_request(ctx: ToolContext, args: DocumentRequestIn) -> dict[str, Any]:
    body = {**args.model_dump(mode="json"), "case_reference": _case_ref(ctx)}
    return _call(ctx, "POST", "/document-requests", json=body)


def ticket_create(ctx: ToolContext, args: TicketCreateIn) -> dict[str, Any]:
    body = {**args.model_dump(mode="json"), "case_reference": _case_ref(ctx)}
    return _call(ctx, "POST", "/tickets", json=body)


def email_send_customer(ctx: ToolContext, args: EmailIn) -> dict[str, Any]:
    body = {**args.model_dump(mode="json"), "case_reference": _case_ref(ctx)}
    return _call(ctx, "POST", "/emails", json=body)


def case_get_details(ctx: ToolContext, args: NoInput) -> dict[str, Any]:
    if ctx.case is None:
        raise ToolError("no case in context")
    docs = ctx.db.scalars(select(Document).where(Document.case_id == ctx.case.id))
    return {
        "reference": ctx.case.reference,
        "case_type": ctx.case.case_type,
        "status": ctx.case.status,
        "customer_ref": ctx.case.customer_ref,
        "application_date": str(ctx.case.application_date) if ctx.case.application_date else None,
        "application": ctx.case.application,
        "documents": [
            {"id": str(d.id), "doc_type": d.doc_type, "filename": d.filename} for d in docs
        ],
    }


def case_add_note(ctx: ToolContext, args: NoteIn) -> dict[str, Any]:
    if ctx.case is None:
        raise ToolError("no case in context")
    note = CaseNote(case_id=ctx.case.id, author=ctx.actor.id, body=args.body)
    ctx.db.add(note)
    ctx.db.flush()
    return {"note_id": str(note.id)}


def case_set_status(ctx: ToolContext, args: StatusIn) -> dict[str, Any]:
    if ctx.case is None:
        raise ToolError("no case in context")
    previous = ctx.case.status
    ctx.case.status = CaseStatus(args.status).value
    ctx.db.add(
        CaseNote(
            case_id=ctx.case.id,
            author=ctx.actor.id,
            body=f"Status {previous} -> {args.status}: {args.reason}",
        )
    )
    ctx.db.flush()
    return {"previous": previous, "status": ctx.case.status}


def policy_search(ctx: ToolContext, args: PolicySearchIn) -> dict[str, Any]:
    from app.rag.search import build_search, default_config

    result = build_search(ctx.db).search(args.query, default_config())
    return {
        "found": result.found,
        "passages": [
            {"citation": p.citation, "heading": p.heading_path, "text": p.text}
            for p in result.passages
        ],
    }


def sanctions_screen(ctx: ToolContext, args: ScreenIn) -> dict[str, Any]:
    params = args.model_dump(mode="json", exclude_none=True)
    return _call(ctx, "GET", "/sanctions/screen", params=params)


# ---------------- registry ----------------

TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            "crm.get_customer",
            "Read a customer's CRM record (name, date of birth, address, KYC status, version).",
            CustomerRef,
            "read",
            crm_get_customer,
        ),
        Tool(
            "registry.get_company",
            "Read a company's registry extract: name, status, officers and shareholders with percentages.",
            CompanyRef,
            "read",
            registry_get_company,
        ),
        Tool(
            "crm.update_customer",
            "Update identity fields or KYC status on a CRM record. Write: needs human approval.",
            CrmUpdateIn,
            "write",
            crm_update_customer,
            risk="high",
            execute_roles=frozenset({"compliance"}),
        ),
        Tool(
            "core_banking.get_customer_status",
            "Read the customer's accounts and their status in core banking.",
            CustomerRef,
            "read",
            core_get_status,
        ),
        Tool(
            "document_request.send",
            "Send the customer a secure request for documents. Write: needs human approval.",
            DocumentRequestIn,
            "write",
            send_document_request,
            risk="low",
            execute_roles=frozenset({"analyst", "compliance"}),
        ),
        Tool(
            "ticket.create",
            "Open a ticket in a work queue (compliance, operations, fraud). Write: needs human approval.",
            TicketCreateIn,
            "write",
            ticket_create,
            risk="low",
            execute_roles=frozenset({"analyst", "compliance"}),
        ),
        Tool(
            "email.send_customer",
            "Email the customer. Never use it to explain an escalation. Write: needs human approval.",
            EmailIn,
            "write",
            email_send_customer,
            risk="medium",
            execute_roles=frozenset({"analyst", "compliance"}),
        ),
        Tool(
            "case.get_details",
            "Read the current case: application form, status and uploaded documents.",
            NoInput,
            "read",
            case_get_details,
        ),
        Tool(
            "case.add_note",
            "Add a note to the case record. Write: needs human approval.",
            NoteIn,
            "write",
            case_add_note,
            risk="low",
            execute_roles=frozenset({"analyst", "compliance"}),
        ),
        Tool(
            "case.set_status",
            "Change the case status (on_hold, escalated, ...). Write: needs human approval.",
            StatusIn,
            "write",
            case_set_status,
            risk="medium",
            execute_roles=frozenset({"analyst", "compliance"}),
        ),
        Tool(
            "policy.search",
            "Search bank policy and return cited passages.",
            PolicySearchIn,
            "read",
            policy_search,
        ),
        Tool(
            "sanctions.screen",
            "Screen a name against the sanctions and PEP lists.",
            ScreenIn,
            "read",
            sanctions_screen,
        ),
    ]
}

BY_LLM_NAME = {t.llm_name: t for t in TOOLS.values()}


def get_tool(name: str) -> Tool | None:
    return TOOLS.get(name) or BY_LLM_NAME.get(name)
