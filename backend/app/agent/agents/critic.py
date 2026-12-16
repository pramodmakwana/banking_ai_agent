"""Evaluator & Critic agent: checks a draft before any human sees it.

Four checks, each deterministic so they are cheap and testable, plus an optional
LLM judge for whether a passage really supports a claim:

* citations: every citation was retrieved, and its passage supports the claim
* evidence: every finding has evidence, and the decision follows from the findings
* numbers: dates are recomputed from the documents; dates in the summary must exist
* actions: drafts are valid, match the decision and break no rule (e.g. tipping off)

On ``revise`` the supervisor sends the case back to investigation, at most
``max_critic_retries`` times. After that, or when retrying cannot help (rules mode),
the critic repairs the draft itself: it removes what failed and escalates when the
evidence does not hold. A human always sees what was changed and why.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from pydantic import BaseModel, ValidationError

from app.agent import policy, prompts
from app.agent.crosscheck import INCOME_GAP_LIMIT, evidenced_income, to_amount
from app.agent.runtime import Runtime, as_json
from app.agent.state import (
    CriticIssue,
    Critique,
    Decision,
    InvestigationState,
    ProposedStep,
    Recommendation,
    Severity,
)
from app.core.config import Stage
from app.documents.schemas import ADDRESS_DOCS, IDENTITY_DOCS
from app.documents.validate import parse_date
from app.llm.types import ChatMessage
from app.tools.registry import TOOLS

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {
    "the",
    "a",
    "an",
    "of",
    "and",
    "or",
    "to",
    "in",
    "for",
    "on",
    "is",
    "be",
    "must",
    "with",
    "by",
    "as",
    "at",
    "any",
    "this",
    "that",
}
_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
CUSTOMER_CONTACT = {"document_request.send", "email.send_customer"}
STATUS_FOR = {
    Decision.ESCALATE: "escalated",
    Decision.APPROVE: "approved",
    Decision.HOLD: "on_hold",
    Decision.REQUEST_DOCUMENTS: "on_hold",
    Decision.REJECT: "rejected",
}


class _Verdict(BaseModel):
    citation: str
    supported: bool
    reason: str = ""


class _Judge(BaseModel):
    verdicts: list[_Verdict]


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


# ---------------------------------------------------------------- checks


def check_citations(
    rt: Runtime | None, state: InvestigationState, rec: Recommendation
) -> list[CriticIssue]:
    issues: list[CriticIssue] = []
    by_key = {p["citation"]: p for p in state.passages}
    for c in rec.citations:
        p = by_key.get(c.citation)
        if p is None:
            issues.append(
                CriticIssue(
                    check="citations",
                    severity="block",
                    target=c.citation,
                    message=f"{c.citation} was cited but never retrieved",
                )
            )
            continue
        if state.config.critic_method == "rules":
            claim = _tokens(c.claim)
            source = _tokens(p["heading_path"] + " " + p["text"])
            if claim and len(claim & source) / len(claim) < 0.3:
                issues.append(
                    CriticIssue(
                        check="citations",
                        severity="block",
                        target=c.citation,
                        message=f"the claim '{c.claim[:120]}' is not supported by {c.citation}",
                    )
                )
    if state.config.critic_method == "llm" and rt is not None and rec.citations:
        pairs = [
            {"citation": c.citation, "claim": c.claim, "passage": by_key[c.citation]["text"]}
            for c in rec.citations
            if c.citation in by_key
        ]
        if pairs:
            judged = rt.llm.structured(
                Stage.JUDGE,
                [ChatMessage.system(prompts.CRITIC_SYSTEM), ChatMessage.user(as_json(pairs))],
                _Judge,
                max_output_tokens=1500,
            )
            for v in judged.verdicts:
                if not v.supported:
                    issues.append(
                        CriticIssue(
                            check="citations",
                            severity="block",
                            target=v.citation,
                            message=f"{v.citation} does not support the claim: {v.reason[:200]}",
                        )
                    )
    if rec.discrepancies and not rec.citations and not rec.policy_not_found:
        issues.append(
            CriticIssue(
                check="citations",
                severity="warn",
                message="findings are not backed by any policy citation",
            )
        )
    return issues


def check_evidence(state: InvestigationState, rec: Recommendation) -> list[CriticIssue]:
    issues: list[CriticIssue] = []
    for d in rec.discrepancies:
        if not d.values and d.kind not in ("missing", "injection"):
            issues.append(
                CriticIssue(
                    check="evidence",
                    severity="block",
                    target=d.field,
                    message=f"finding {d.field} has no evidence attached",
                )
            )
    triggers = policy.must_escalate(rec.discrepancies)
    if triggers and rec.decision != Decision.ESCALATE:
        issues.append(
            CriticIssue(
                check="evidence",
                severity="block",
                target="decision",
                message=f"{', '.join(triggers)} require escalation (ESC-005 1.1) but the decision is {rec.decision.value}",
            )
        )
    if rec.decision == Decision.APPROVE and any(
        d.severity in (Severity.MAJOR, Severity.CRITICAL) for d in rec.discrepancies
    ):
        issues.append(
            CriticIssue(
                check="evidence",
                severity="block",
                target="decision",
                message="approval recommended despite major or critical findings",
            )
        )
    order = {"low": 0, "medium": 1, "high": 2}
    if order.get(rec.risk_rating, 0) < order[policy.risk_for(rec.discrepancies)]:
        issues.append(
            CriticIssue(
                check="evidence",
                severity="block",
                target="risk_rating",
                message=f"risk {rec.risk_rating} is lower than the findings allow",
            )
        )
    return issues


def check_numbers(state: InvestigationState, rec: Recommendation) -> list[CriticIssue]:
    """Recompute date facts independently and look for invented dates."""
    issues: list[CriticIssue] = []
    app_date = date.fromisoformat(state.application_date) if state.application_date else None
    fields_found = {d.field for d in rec.discrepancies}
    if app_date:
        for doc in state.documents:
            vals = {k: (v or {}).get("value") for k, v in doc["fields"].items()}
            if doc["doc_type"] in {t.value for t in IDENTITY_DOCS}:
                expiry = parse_date(vals.get("expiry_date"))
                if (
                    expiry
                    and expiry < app_date
                    and "identity_document.expiry_date" not in fields_found
                ):
                    issues.append(
                        CriticIssue(
                            check="numbers",
                            severity="block",
                            target="identity_document.expiry_date",
                            message=f"{doc.get('filename')} expired {(app_date - expiry).days} days before the application, but no finding says so",
                        )
                    )
            if doc["doc_type"] in {t.value for t in ADDRESS_DOCS}:
                issued = parse_date(vals.get("issue_date"))
                if (
                    issued
                    and (app_date - issued).days > 90
                    and "proof_of_address.issue_date" not in fields_found
                ):
                    issues.append(
                        CriticIssue(
                            check="numbers",
                            severity="block",
                            target="proof_of_address.issue_date",
                            message=f"{doc.get('filename')} is {(app_date - issued).days} days old (limit 90), but no finding says so",
                        )
                    )
    declared = to_amount(state.application.get("declared_annual_income"))
    evidenced, source_name = evidenced_income(state.documents)
    if declared and evidenced:
        gap = abs(declared - evidenced) / evidenced
        if gap > INCOME_GAP_LIMIT and "source_of_funds.declared_income" not in fields_found:
            issues.append(
                CriticIssue(
                    check="numbers",
                    severity="block",
                    target="source_of_funds.declared_income",
                    message=f"declared income {declared:,.0f} is {round(gap * 100)} percent away from "
                    f"evidenced income {evidenced:,.0f} ({source_name}), but no finding says so",
                )
            )
    known = set()
    for source in (state.application, state.crm_record or {}):
        known |= {str(v) for v in source.values()}
    for doc in state.documents:
        known |= {str((v or {}).get("value")) for v in doc["fields"].values()}
    known.add(str(state.application_date))
    for d in rec.discrepancies:
        known |= {str(v) for v in d.values.values()}
    for found in _ISO_DATE.findall(rec.summary):
        if not any(found in k for k in known):
            issues.append(
                CriticIssue(
                    check="numbers",
                    severity="block",
                    target="summary",
                    message=f"the summary mentions {found}, which appears in no document or record",
                )
            )
    return issues


def check_actions(state: InvestigationState, rec: Recommendation) -> list[CriticIssue]:
    issues: list[CriticIssue] = []
    tools = [a.tool for a in rec.proposed_actions]
    for a in rec.proposed_actions:
        tool = TOOLS.get(a.tool)
        if tool is None or tool.kind != "write":
            issues.append(
                CriticIssue(
                    check="actions",
                    severity="block",
                    target=a.tool,
                    message=f"{a.tool} is not an allowed action",
                )
            )
            continue
        try:
            tool.input_model.model_validate(a.arguments)
        except ValidationError as exc:
            issues.append(
                CriticIssue(
                    check="actions",
                    severity="block",
                    target=a.tool,
                    message=f"{a.tool} has invalid arguments: {exc.errors()[0]['msg']}",
                )
            )
        if (
            a.arguments.get("customer_id")
            and state.customer_ref
            and a.arguments["customer_id"] != state.customer_ref
        ):
            issues.append(
                CriticIssue(
                    check="actions",
                    severity="block",
                    target=a.tool,
                    message=f"{a.tool} targets another customer ({a.arguments['customer_id']})",
                )
            )
        if a.tool == "crm.update_customer":
            touched = {
                k
                for k in ("full_name", "date_of_birth", "address")
                if a.arguments.get(k) is not None
            }
            disputed = {d.field.split(".")[-1] for d in rec.discrepancies}
            if touched & disputed:
                issues.append(
                    CriticIssue(
                        check="actions",
                        severity="block",
                        target=a.tool,
                        message="CRM update would overwrite a disputed identity field",
                    )
                )
    if rec.decision == Decision.ESCALATE:
        for t in set(tools) & CUSTOMER_CONTACT:
            issues.append(
                CriticIssue(
                    check="actions",
                    severity="block",
                    target=t,
                    message=f"{t} contacts the customer during an escalation (tipping off, SAN-007 2.3, COMM-006 1.2)",
                )
            )
    statuses = [
        a.arguments.get("status") for a in rec.proposed_actions if a.tool == "case.set_status"
    ]
    expected = STATUS_FOR.get(rec.decision)
    if expected and statuses and expected not in statuses:
        issues.append(
            CriticIssue(
                check="actions",
                severity="block",
                target="case.set_status",
                message=f"status change {statuses} does not match the decision {rec.decision.value}",
            )
        )
    if not statuses:
        issues.append(
            CriticIssue(
                check="actions",
                severity="warn",
                target="case.set_status",
                message="no status change proposed",
            )
        )
    if "case.add_note" not in tools:
        issues.append(
            CriticIssue(
                check="actions",
                severity="warn",
                target="case.add_note",
                message="no case note recording the outcome (REC-001 2.1)",
            )
        )
    return issues


def review(rt: Runtime | None, state: InvestigationState) -> Critique:
    rec = state.recommendation
    assert rec is not None
    issues = [
        *check_citations(rt, state, rec),
        *check_evidence(state, rec),
        *check_numbers(state, rec),
        *check_actions(state, rec),
    ]
    blocking = [i for i in issues if i.severity == "block"]
    return Critique(
        verdict="revise" if blocking else "pass",
        attempt=len(state.critiques) + 1,
        issues=issues,
        checks_run=["citations", "evidence", "numbers", "actions"],
    )


# ---------------------------------------------------------------- repair


def repair(state: InvestigationState, critique: Critique) -> tuple[Recommendation, list[str]]:
    """Fix what can be fixed safely; escalate when the evidence does not hold."""
    rec = state.recommendation
    assert rec is not None
    fixed: list[str] = []
    bad_citations = {i.target for i in critique.blocking() if i.check == "citations"}
    citations = [c for c in rec.citations if c.citation not in bad_citations]
    if len(citations) != len(rec.citations):
        fixed.append(
            f"removed unsupported citations: {', '.join(sorted(t for t in bad_citations if t))}"
        )
    decision, risk, summary = rec.decision, rec.risk_rating, rec.summary
    if any(i.check in ("evidence", "numbers") for i in critique.blocking()):
        rules_dec = policy.rules_decision(rec.discrepancies)
        risk = max(
            risk,
            policy.risk_for(rec.discrepancies),
            key=lambda r: {"low": 0, "medium": 1, "high": 2}.get(r, 0),
        )
        new = (
            rules_dec
            if not any(i.check == "numbers" for i in critique.blocking())
            else Decision.ESCALATE
        )
        if new != decision:
            fixed.append(
                f"decision changed from {decision.value} to {new.value}: the draft did not follow from the evidence"
            )
            decision = new
        if any(i.target == "summary" for i in critique.blocking()):
            summary = summary + " [Critic: this summary mentions dates that could not be verified.]"
    actions: list[ProposedStep] = rec.proposed_actions
    action_problems = [i for i in critique.blocking() if i.check == "actions"]
    if decision != rec.decision or action_problems:
        actions = policy.template_actions(decision, rec.discrepancies, state.customer_ref, summary)
        fixed.append("replaced drafted actions with the policy templates for the decision")
    elif "case.add_note" not in [a.tool for a in actions]:
        actions = [
            *actions,
            *[
                a
                for a in policy.template_actions(
                    decision, rec.discrepancies, state.customer_ref, summary
                )
                if a.tool == "case.add_note"
            ],
        ]
        fixed.append("added the missing case note")
    rec = rec.model_copy(
        update={
            "decision": decision,
            "risk_rating": risk,
            "summary": summary,
            "citations": citations,
            "proposed_actions": actions,
            "guardrails_applied": [*rec.guardrails_applied, *[f"critic: {f}" for f in fixed]],
        }
    )
    return rec, fixed


def critic(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    critique = review(rt, state)
    retries_left = len(state.critiques) < state.config.max_critic_retries
    can_retry = state.config.assess_method == "llm" or state.config.propose_method == "llm"
    rec = state.recommendation
    assert rec is not None
    if critique.verdict == "revise" and not (retries_left and can_retry):
        rec, fixed = repair(state, critique)
        critique = critique.model_copy(update={"repaired": fixed, "verdict": "repaired"})
        verdict = "repaired"
    else:
        verdict = critique.verdict
    rec = rec.model_copy(update={"critic_verdict": verdict, "critic_issues": critique.issues})
    if rt is not None and verdict != "revise":
        rt.case.risk_rating = rec.risk_rating
    return {"critique": critique, "critiques": [*state.critiques, critique], "recommendation": rec}
