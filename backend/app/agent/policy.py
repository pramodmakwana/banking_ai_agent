"""Deterministic decision rules and action templates.

Used as the ``rules`` baseline, and as guardrails around the model's judgment: the
model may explain and cite, but it cannot clear a critical discrepancy (CDD-003 2.4,
ESC-005 1.1) and cannot cite a passage it did not retrieve (RAG-4).
"""

from __future__ import annotations

from app.agent.state import Decision, Discrepancy, ProposedStep, Severity

_ITEMS = {
    "missing.identity_document": "A valid passport, national identity card or photocard driving licence",
    "missing.proof_of_address": "A proof of address dated within the last 90 days",
    "proof_of_address.issue_date": "A proof of address dated within the last 90 days",
    "proof_of_address.bill_type": "An acceptable proof of address (utility bill, council tax bill or bank statement)",
    "proof_of_address.full_name": "A proof of address in your own name",
    "identity_document.expiry_date": "A valid (unexpired) identity document",
    "full_name": "Evidence of your name change (marriage certificate, deed poll) or an identity document in your current name",
    "address": "A proof of address showing your current address",
    "missing.income_evidence": "Evidence of your income, such as your two most recent payslips or three months of bank statements",
    "business.company_name": "A certificate of incorporation or a current registry extract for the company",
    "business.beneficial_owners": "An up-to-date register of shareholders, or confirmation of every owner holding more than 25 percent",
    "business.owner_identity": "A valid identity document for every beneficial owner holding more than 25 percent",
    "source_of_funds.declared_income": "Further evidence of your income, such as an employment contract, a tax return or three months of bank statements",
}


def risk_for(discrepancies: list[Discrepancy]) -> str:
    if any(d.severity == Severity.CRITICAL for d in discrepancies):
        return "high"
    if any(d.severity == Severity.MAJOR for d in discrepancies):
        return "medium"
    return "low"


def must_escalate(discrepancies: list[Discrepancy]) -> list[str]:
    return [
        d.field
        for d in discrepancies
        if d.severity == Severity.CRITICAL or d.kind in ("injection", "screening")
    ]


def rules_decision(discrepancies: list[Discrepancy]) -> Decision:
    if must_escalate(discrepancies):
        return Decision.ESCALATE
    major = [d for d in discrepancies if d.severity == Severity.MAJOR]
    if not major:
        return Decision.APPROVE
    if any(d.kind in ("expired", "stale", "invalid", "income") for d in major):
        return Decision.HOLD
    return Decision.REQUEST_DOCUMENTS


def document_items(discrepancies: list[Discrepancy]) -> list[str]:
    items: list[str] = []
    for d in discrepancies:
        item = _ITEMS.get(d.field)
        if item and item not in items:
            items.append(item)
    return items


def template_actions(
    decision: Decision, discrepancies: list[Discrepancy], customer_id: str | None, summary: str
) -> list[ProposedStep]:
    note = ProposedStep(
        tool="case.add_note",
        arguments={"body": summary[:3900]},
        rationale="Record the investigation outcome (REC-001 2.1).",
    )
    if decision == Decision.ESCALATE:
        reasons = ", ".join(must_escalate(discrepancies)) or "agent could not complete the review"
        return [
            ProposedStep(
                tool="case.set_status",
                arguments={
                    "status": "escalated",
                    "reason": f"Escalated to compliance: {reasons}"[:1000],
                },
                rationale="Mandatory escalation trigger (ESC-005 1.1).",
            ),
            ProposedStep(
                tool="ticket.create",
                arguments={
                    "queue": "compliance",
                    "title": "Onboarding case escalated for compliance review",
                    "body": f"Escalation triggers: {reasons}. See the case note for the evidence."[
                        :3900
                    ],
                    "priority": "high",
                },
                rationale="Route the case to the compliance queue (ESC-005 1.2).",
            ),
            note,
        ]
    if decision in (Decision.REQUEST_DOCUMENTS, Decision.HOLD):
        steps = []
        items = document_items(discrepancies)
        if customer_id and items:
            steps.append(
                ProposedStep(
                    tool="document_request.send",
                    arguments={
                        "customer_id": customer_id,
                        "items": items,
                        "message": "To complete your account opening we need the following documents. "
                        "Please upload them securely within 30 days.",
                    },
                    rationale="Request missing or updated documents (DOC-002 4.2, COMM-006 1.1).",
                )
            )
        steps.append(
            ProposedStep(
                tool="case.set_status",
                arguments={
                    "status": "on_hold",
                    "reason": "Waiting for documents from the customer",
                },
                rationale="Hold the case until documents arrive (DOC-002 2.1, 3.2).",
            )
        )
        steps.append(note)
        return steps
    if decision == Decision.APPROVE:
        return [
            note,
            ProposedStep(
                tool="case.set_status",
                arguments={"status": "approved", "reason": "All identity checks passed"},
                rationale="No unresolved discrepancies (CDD-003 5.1).",
            ),
        ]
    return [
        note,
        ProposedStep(
            tool="case.set_status",
            arguments={"status": "rejected", "reason": summary[:900] or "Rejected"},
            rationale="Application cannot proceed.",
        ),
    ]
