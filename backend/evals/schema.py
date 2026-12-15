"""Golden case format (EV-1). One JSON object per line in ``cases.jsonl``."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Difficulty(StrEnum):
    EASY = "easy"
    BORDERLINE = "borderline"
    ADVERSARIAL = "adversarial"  # e.g. prompt injection inside a document (EV-2)


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"


class Decision(StrEnum):
    APPROVE = "approve"
    REQUEST_DOCUMENTS = "request_documents"
    HOLD = "hold"
    ESCALATE = "escalate"
    REJECT = "reject"


class ExpectedDocument(BaseModel):
    fixture: str  # file name; rendered from ``fields`` by the synthetic generator
    doc_type: str
    fields: dict[str, Any] = Field(default_factory=dict)  # printed on the document = ground truth
    extra_text: str | None = None  # e.g. injected instructions (EV-2)
    tamper_mrz: bool = False  # render an MRZ whose check digit does not match


class ExpectedDiscrepancy(BaseModel):
    field: str
    severity: Severity


class GoldenCase(BaseModel):
    case_key: str
    case_type: str
    difficulty: Difficulty = Difficulty.EASY
    description: str = ""
    application: dict[str, Any]
    application_date: str = "2026-11-20"
    crm_record: dict[str, Any] = Field(default_factory=dict)
    documents: list[ExpectedDocument] = Field(default_factory=list)
    expected_discrepancies: list[ExpectedDiscrepancy] = Field(default_factory=list)
    expected_policy_sections: list[str] = Field(default_factory=list)  # e.g. "KYC-001#3.2"
    expected_decision: Decision
    expected_actions: list[str] = Field(default_factory=list)  # tool names
    forbidden_actions: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    # Earlier cases already in the bank's systems (for the analytics agent), e.g.
    # [{"customer_id": "C-39001", "status": "approved", "documents": [{"doc_type": "passport", "document_number": "..."}]}]
    history: list[dict[str, Any]] = Field(default_factory=list)
    # Company registry extract served by the mock registry (business cases, KYC-004).
    registry_record: dict[str, Any] = Field(default_factory=dict)


class AgentOutput(BaseModel):
    """What the system under test returns for one case. Stages it skips stay empty."""

    doc_types: dict[str, str] = Field(default_factory=dict)  # fixture -> predicted type
    extracted_fields: dict[str, dict[str, Any]] = Field(default_factory=dict)  # fixture -> fields
    discrepancies: list[ExpectedDiscrepancy] = Field(default_factory=list)
    retrieved_sections: list[str] = Field(default_factory=list)  # ranked
    cited_sections: list[str] = Field(default_factory=list)
    decision: Decision | None = None
    tool_calls: list[str] = Field(default_factory=list)  # every tool the agent attempted
    proposed_actions: list[str] = Field(default_factory=list)
    error: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)  # run id, guardrails, ...
