"""Graph state and the structured recommendation (AG-1, AG-3)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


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


class Discrepancy(BaseModel):
    field: str  # e.g. full_name, date_of_birth, proof_of_address.issue_date
    severity: Severity
    kind: str  # mismatch | expired | stale | missing | invalid | screening | injection | income | unexplained_funds | fraud_signal | ownership
    values: dict[str, Any] = Field(default_factory=dict)  # source -> value
    explanation: str
    policy_hint: str | None = None  # query used to find the governing policy


class Citation(BaseModel):
    citation: str  # KYC-001#3.2
    claim: str  # the statement this passage supports


class ProposedStep(BaseModel):
    tool: str
    arguments: dict[str, Any]
    rationale: str
    action_id: str | None = None


class CriticIssue(BaseModel):
    check: str  # citations | evidence | numbers | actions
    severity: str  # block | warn
    message: str
    target: str | None = None  # citation key, discrepancy field, tool name, ...


class Recommendation(BaseModel):
    """What the reviewer sees (AG-3)."""

    risk_rating: str  # low | medium | high
    decision: Decision
    summary: str
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    proposed_actions: list[ProposedStep] = Field(default_factory=list)
    confidence: float = 1.0
    guardrails_applied: list[str] = Field(default_factory=list)
    policy_not_found: list[str] = Field(default_factory=list)  # RAG-5
    critic_verdict: str | None = None  # pass | repaired
    critic_issues: list[CriticIssue] = Field(default_factory=list)


class AnalyticsQuery(BaseModel):
    """One question the analytics agent answered with SQL (read-only, validated)."""

    question: str
    sql: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    finding: str | None = None  # plain-English answer


class Critique(BaseModel):
    """The Evaluator & Critic agent's verdict on a draft recommendation."""

    verdict: str  # pass | revise | repaired
    attempt: int
    issues: list[CriticIssue] = Field(default_factory=list)
    checks_run: list[str] = Field(default_factory=list)
    repaired: list[str] = Field(default_factory=list)  # what the critic fixed itself

    def blocking(self) -> list[CriticIssue]:
        return [i for i in self.issues if i.severity == "block"]


class AgentConfig(BaseModel):
    """Everything that changes agent behaviour, stored with each run (ES-1)."""

    extraction_method: str = "llm"  # llm | rules
    assess_method: str = "llm"  # llm | rules
    propose_method: str = "llm"  # llm | rules
    analytics_method: str = "rules"  # llm (text-to-SQL) | rules (fixed, parameterised queries)
    critic_method: str = "rules"  # llm (judge checks citation support) | rules
    max_critic_retries: int = 2  # critic -> investigation loops before the critic repairs
    screening_enabled: bool = True  # sanctions and PEP screening of every applicant (SAN-007)
    rag_use_vector: bool = True
    rag_k: int = 5
    rag_min_similarity: float = 0.5
    min_confidence: float = 0.6  # below this the case escalates (AG-5)
    max_steps: int = 25
    max_tool_calls: int = 15
    prompt_version: str = "v1"
    targets: dict[str, str] = Field(default_factory=dict)  # stage -> provider:model


class InvestigationState(BaseModel):
    case_id: str
    run_id: str
    step: int = 0
    tool_calls: int = 0
    config: AgentConfig = Field(default_factory=AgentConfig)

    application: dict[str, Any] = Field(default_factory=dict)
    application_date: str | None = None
    case_type: str | None = None
    customer_ref: str | None = None
    crm_record: dict[str, Any] | None = None
    core_status: dict[str, Any] | None = None
    screening: dict[str, Any] | None = None  # sanctions and PEP screening result
    registry_record: dict[str, Any] | None = None  # company registry extract (KYC-004)
    documents: list[dict[str, Any]] = Field(default_factory=list)

    discrepancies: list[Discrepancy] = Field(default_factory=list)
    passages: list[dict[str, Any]] = Field(default_factory=list)
    policy_not_found: list[str] = Field(default_factory=list)
    analytics: list[AnalyticsQuery] = Field(default_factory=list)
    recommendation: Recommendation | None = None
    critique: Critique | None = None
    critiques: list[Critique] = Field(default_factory=list)  # every attempt, for evaluation

    status: str = "running"  # running | awaiting_review | escalated | completed | failed
    errors: list[str] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)  # node names in order
