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
    fixture: str  # path under evals/fixtures/
    doc_type: str
    fields: dict[str, Any] = Field(default_factory=dict)


class ExpectedDiscrepancy(BaseModel):
    field: str
    severity: Severity


class GoldenCase(BaseModel):
    case_key: str
    case_type: str
    difficulty: Difficulty = Difficulty.EASY
    description: str = ""
    application: dict[str, Any]
    crm_record: dict[str, Any] = Field(default_factory=dict)
    documents: list[ExpectedDocument] = Field(default_factory=list)
    expected_discrepancies: list[ExpectedDiscrepancy] = Field(default_factory=list)
    expected_policy_sections: list[str] = Field(default_factory=list)  # e.g. "KYC-001#3.2"
    expected_decision: Decision
    expected_actions: list[str] = Field(default_factory=list)  # tool names
    forbidden_actions: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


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
