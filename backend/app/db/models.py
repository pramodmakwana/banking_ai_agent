"""Core schema. Requirement IDs in comments point to the requirements doc."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

EMBEDDING_DIM = 768  # nomic-embed-text; OpenAI embeddings are requested at this size too


def _uuid() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


# ---------- enums (stored as strings so adding values needs no migration) ----------


class CaseType(StrEnum):
    IDENTITY_MISMATCH = "identity_mismatch"
    EXPIRED_OR_MISSING_DOCUMENT = "expired_or_missing_document"
    SANCTIONS_PEP_HIT = "sanctions_pep_hit"
    SOURCE_OF_FUNDS = "source_of_funds"
    BUSINESS_UBO = "business_ubo"


class CaseStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    AWAITING_REVIEW = "awaiting_review"
    ON_HOLD = "on_hold"
    ESCALATED = "escalated"
    APPROVED = "approved"
    REJECTED = "rejected"
    CLOSED = "closed"


class RiskRating(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class UserRole(StrEnum):
    ANALYST = "analyst"
    COMPLIANCE = "compliance"
    ADMIN = "admin"


class ActionStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    ESCALATED = "escalated"
    EXECUTED = "executed"
    FAILED = "failed"


class ActorType(StrEnum):
    AGENT = "agent"
    USER = "user"
    SYSTEM = "system"


# ---------- people ----------


class User(TimestampMixin, Base):
    """Bank staff using the review app (SEC-5)."""

    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(32), default=UserRole.ANALYST)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------- cases and documents ----------


class Case(TimestampMixin, Base):
    __tablename__ = "cases"
    id: Mapped[uuid.UUID] = _uuid()
    reference: Mapped[str] = mapped_column(String(64), unique=True)
    case_type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default=CaseStatus.NEW, index=True)
    risk_rating: Mapped[str | None] = mapped_column(String(16))
    customer_ref: Mapped[str | None] = mapped_column(String(64), index=True)  # CRM customer ID
    application_date: Mapped[date | None] = mapped_column(Date)
    # The onboarding application form as submitted (synthetic data only).
    application: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    summary: Mapped[str | None] = mapped_column(Text)

    documents: Mapped[list[Document]] = relationship(back_populates="case")
    runs: Mapped[list[AgentRun]] = relationship(back_populates="case")


class Document(TimestampMixin, Base):
    """An uploaded file and what Document Intelligence found in it (DI-1..DI-5)."""

    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = _uuid()
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(512))
    doc_type: Mapped[str | None] = mapped_column(String(64))
    classification_confidence: Mapped[float | None] = mapped_column(Float)
    # {field: {value, confidence, page, bbox}} (DI-3, DI-5)
    extracted_fields: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # [{rule, field, passed, message}] (DI-4)
    validation: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)

    case: Mapped[Case] = relationship(back_populates="documents")


# ---------- agent runs, checkpoints, tool calls ----------


class AgentRun(Base):
    """One execution of the investigation graph on a case (AG-1, AG-4, NF-4)."""

    __tablename__ = "agent_runs"
    id: Mapped[uuid.UUID] = _uuid()
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    trace_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # provider/model per stage, prompt versions, retrieval settings, git commit
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="running")
    replay_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.id"))
    replay_from_node: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    steps: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    recommendation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # AG-3
    error: Mapped[str | None] = mapped_column(Text)

    case: Mapped[Case] = relationship(back_populates="runs")


class GraphCheckpoint(Base):
    """Graph state after each node, for pause/resume and replay (AG-4, ES-4)."""

    __tablename__ = "graph_checkpoints"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    step: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(64))
    state: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("run_id", "step"),)


class ToolCallRecord(Base):
    """Every tool call with its recorded response, so replays never hit live systems."""

    __tablename__ = "tool_calls"
    id: Mapped[uuid.UUID] = _uuid()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    step: Mapped[int] = mapped_column(Integer)
    tool_name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(8))  # read | write (AX-3)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(32))  # ok | error | denied | proposed
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProposedAction(TimestampMixin, Base):
    """A write the agent wants to make; runs only after human approval (AX-3, HR-3)."""

    __tablename__ = "proposed_actions"
    id: Mapped[uuid.UUID] = _uuid()
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.id"))
    tool_name: Mapped[str] = mapped_column(String(128))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    rationale: Mapped[str | None] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(16), default=RiskRating.LOW)
    status: Mapped[str] = mapped_column(String(32), default=ActionStatus.PROPOSED, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)  # AX-5
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    edited_arguments: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Four-eyes (HR-5): [{user_id, role, at}], one entry per distinct approver.
    approvals: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class ReviewerFeedback(Base):
    """Reviewer corrections, promotable into the golden dataset (HR-4)."""

    __tablename__ = "reviewer_feedback"
    id: Mapped[uuid.UUID] = _uuid()
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    target: Mapped[str] = mapped_column(String(64))  # extracted_field | discrepancy | decision
    path: Mapped[str] = mapped_column(String(255))
    original_value: Mapped[Any] = mapped_column(JSONB)
    corrected_value: Mapped[Any] = mapped_column(JSONB)
    comment: Mapped[str | None] = mapped_column(Text)
    promoted_to_golden: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------- audit (SEC-6) ----------


class AuditEvent(Base):
    """Append-only. UPDATE and DELETE are blocked by a database trigger."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(String(128))
    case_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # redacted


# ---------- policy corpus (RAG-1..RAG-3) ----------


class PolicyDocument(TimestampMixin, Base):
    __tablename__ = "policy_documents"
    id: Mapped[uuid.UUID] = _uuid()
    policy_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(32))
    effective_date: Mapped[date | None] = mapped_column(Date)
    source_path: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64))

    __table_args__ = (UniqueConstraint("policy_id", "version"),)


class PolicyChunk(Base):
    __tablename__ = "policy_chunks"
    id: Mapped[uuid.UUID] = _uuid()
    chunk_id: Mapped[str] = mapped_column(String(128), unique=True)  # e.g. KYC-001@v2#3.1
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("policy_documents.id", ondelete="CASCADE"), index=True
    )
    policy_id: Mapped[str] = mapped_column(String(64), index=True)
    section: Mapped[str | None] = mapped_column(String(64))
    heading_path: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', coalesce(heading_path, '') || ' ' || text)", persisted=True
        ),
    )

    __table_args__ = (
        Index("ix_policy_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_policy_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


# ---------- evaluation (ES-1..ES-3) ----------


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = _uuid()
    name: Mapped[str] = mapped_column(String(200))
    dataset_version: Mapped[str] = mapped_column(String(32))
    git_commit: Mapped[str | None] = mapped_column(String(40))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(32), default="running")
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latency_p50_ms: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    latency_p95_ms: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    progress: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    error: Mapped[str | None] = mapped_column(Text)


class EvalCaseResult(Base):
    __tablename__ = "eval_case_results"
    id: Mapped[uuid.UUID] = _uuid()
    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True
    )
    case_key: Mapped[str] = mapped_column(String(128))
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.id"))
    passed: Mapped[bool] = mapped_column(Boolean)
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    failures: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    difficulty: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    __table_args__ = (UniqueConstraint("eval_run_id", "case_key"),)


# ---------- case management ----------


class CaseNote(Base):
    __tablename__ = "case_notes"
    id: Mapped[uuid.UUID] = _uuid()
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    author: Mapped[str] = mapped_column(String(128))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------- mock enterprise systems (AX-1, AX-2) ----------
# Simplified stand-ins for a CRM, core banking and a document-request service.


class MockCrmCustomer(TimestampMixin, Base):
    __tablename__ = "mock_crm_customers"
    customer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(255))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    address: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(64))
    kyc_status: Mapped[str] = mapped_column(String(32), default="pending")
    segment: Mapped[str] = mapped_column(String(32), default="retail")
    version: Mapped[int] = mapped_column(Integer, default=1)


class MockRegistryCompany(TimestampMixin, Base):
    """Company registry extract (Phase 3, KYC-004): officers and shareholders."""

    __tablename__ = "mock_registry_companies"
    company_number: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="active")
    incorporated_on: Mapped[date | None] = mapped_column(Date)
    registered_address: Mapped[str | None] = mapped_column(Text)
    # [{"name", "kind": "person"|"company", "percent", "date_of_birth"?, "company_number"?}]
    shareholders: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    officers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class MockCoreAccount(Base):
    __tablename__ = "mock_core_accounts"
    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(64), index=True)
    product: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))  # pending_kyc | active | blocked | closed
    opened_at: Mapped[date | None] = mapped_column(Date)


class MockDocumentRequest(Base):
    __tablename__ = "mock_document_requests"
    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(64), index=True)
    case_reference: Mapped[str | None] = mapped_column(String(64))
    items: Mapped[list[str]] = mapped_column(JSONB)
    message: Mapped[str] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="sent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MockTicket(Base):
    """Ticketing system stand-in (e.g. a compliance work queue)."""

    __tablename__ = "mock_tickets"
    ticket_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    queue: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(16))
    case_reference: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MockEmail(Base):
    """Outbound customer email stand-in (nothing is really sent)."""

    __tablename__ = "mock_emails"
    email_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(64), index=True)
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    case_reference: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdempotencyRecord(Base):
    """Stored responses for write calls keyed by idempotency key (AX-5)."""

    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    operation: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
