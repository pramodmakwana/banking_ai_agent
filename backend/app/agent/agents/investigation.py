"""Investigation & Analytics agent.

* ``cross_check``: compare application, documents and CRM (deterministic, AG-2).
* ``analytics``: answer case-history questions with read-only SQL. In ``llm`` mode the
  model writes the SQL (text-to-SQL); every query is validated and run as a role that
  can only read hashed analytics views. Findings come from the rows, not the model.
* ``assess``: weigh findings against policy and recommend a decision, inside guardrails.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.agent import policy, prompts
from app.agent.crosscheck import cross_check as run_cross_check
from app.agent.crosscheck import hit_rank, screening_findings, screening_subjects
from app.agent.runtime import Runtime, as_json
from app.agent.state import (
    AnalyticsQuery,
    Citation,
    Decision,
    Discrepancy,
    InvestigationState,
    Recommendation,
    Severity,
)
from app.analytics.sql import fingerprint, run_readonly, schema_prompt
from app.core.config import Stage
from app.documents.schemas import IDENTITY_DOCS
from app.llm.types import ChatMessage

# ---------------------------------------------------------------- cross-check


def cross_check(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    app_date = date.fromisoformat(state.application_date) if state.application_date else None
    found = run_cross_check(
        state.application, state.documents, state.crm_record, app_date, state.registry_record
    )
    update: dict[str, Any] = {}
    found += screen(rt, state, update)
    rank = {Severity.CRITICAL: 0, Severity.MAJOR: 1, Severity.MINOR: 2}
    update["discrepancies"] = sorted(found, key=lambda d: (rank[d.severity], d.field))
    update["tool_calls"] = state.tool_calls
    return update


def screen(rt: Runtime, state: InvestigationState, update: dict[str, Any]) -> list[Discrepancy]:
    """Screen the applicant, and for a business its owners and its name, against the
    sanctions and PEP lists (SAN-007 1.1, KYC-004).

    A failed screening is never treated as a clear result: it is recorded as an error
    and the case escalates (AG-5).
    """
    if not state.config.screening_enabled:
        return []
    subjects = screening_subjects(state.application, state.registry_record)
    results: list[dict[str, Any]] = []
    findings: list[Discrepancy] = []
    for subject in subjects:
        args: dict[str, Any] = {"full_name": subject["full_name"]}
        if subject.get("date_of_birth"):
            args["date_of_birth"] = subject["date_of_birth"]
        result = rt.tool(
            state, "sanctions.screen", args, rationale="Mandatory sanctions and PEP screening"
        )
        if result["status"] != "ok":
            update["errors"] = [*state.errors, f"screening failed: {result.get('error')}"]
            return [
                Discrepancy(
                    field="screening.unavailable",
                    severity=Severity.CRITICAL,
                    kind="screening",
                    values={"subject": subject["full_name"]},
                    explanation="Sanctions and PEP screening could not be completed, so the applicant is not cleared.",
                    policy_hint="every applicant screened sanctions PEP before account opened",
                )
            ]
        results.append(result["output"])
        findings += screening_findings(result["output"])
    update["screening"] = {"subjects": len(subjects), "results": results}
    # One finding per list across all subjects: keep the strongest.
    best: dict[str, Discrepancy] = {}
    for d in findings:
        cur = best.get(d.field)
        if cur is None or hit_rank(d) > hit_rank(cur):
            best[d.field] = d
    return list(best.values())


# ---------------------------------------------------------------- analytics (text-to-SQL)

_HEX = re.compile(r"^[0-9a-f]{32}$")
_REF = re.compile(r"^[A-Za-z0-9-]{1,64}$")
SHARED_ADDRESS_THRESHOLD = 3


class _SqlPlan(BaseModel):
    queries: list[dict[str, str]] = Field(description="[{question_id, sql}]")


def _questions(state: InvestigationState, case_id: str) -> list[dict[str, Any]]:
    hashes = sorted(
        {
            h
            for d in state.documents
            if d["doc_type"] in {t.value for t in IDENTITY_DOCS}
            and (h := fingerprint((d["fields"].get("document_number") or {}).get("value")))
        }
    )
    customer = state.customer_ref or ""
    address = fingerprint(
        (state.crm_record or {}).get("address") or state.application.get("address")
    )
    if not all(_HEX.match(h) for h in hashes) or (customer and not _REF.match(customer)):
        return []
    quoted = ", ".join(f"'{h}'" for h in hashes) or "NULL"
    out = []
    if hashes:
        out.append(
            {
                "id": "document_reuse",
                "question": "Which other customers submitted an identity document with any of these "
                f"document_number_hash values: {', '.join(hashes)}? Exclude customer {customer!r} "
                f"and case {case_id}. Return columns customer_ref and case_id.",
                "columns": {"customer_ref", "case_id"},
                "sql": "SELECT DISTINCT customer_ref, case_id FROM analytics_documents "
                f"WHERE document_number_hash IN ({quoted}) "
                f"AND customer_ref IS DISTINCT FROM '{customer}' AND case_id <> '{case_id}'",
            }
        )
    if customer:
        out.append(
            {
                "id": "case_history",
                "question": f"What earlier cases does customer {customer!r} have, other than case "
                f"{case_id}? Return columns case_id, status and risk_rating.",
                "columns": {"case_id", "status", "risk_rating"},
                "sql": "SELECT case_id, status, risk_rating FROM analytics_cases "
                f"WHERE customer_ref = '{customer}' AND case_id <> '{case_id}' ORDER BY created_at DESC",
            }
        )
    if address and _HEX.match(address):
        out.append(
            {
                "id": "shared_address",
                "question": f"How many CRM customers other than {customer!r} have address_hash "
                f"{address!r}? Return one column named n.",
                "columns": {"n"},
                "sql": "SELECT count(*) AS n FROM analytics_customers "
                f"WHERE address_hash = '{address}' AND customer_id IS DISTINCT FROM '{customer}'",
            }
        )
    return out


def analytics(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    case_id = str(rt.case.id)
    questions = _questions(state, case_id)
    if not questions:
        return {"analytics": []}
    generated: dict[str, str] = {}
    if state.config.analytics_method == "llm":
        plan = rt.llm.structured(
            Stage.ASSESS,
            [
                ChatMessage.system(prompts.SQL_SYSTEM.format(schema=schema_prompt())),
                ChatMessage.user("\n".join(f"[{q['id']}] {q['question']}" for q in questions)),
            ],
            _SqlPlan,
            max_output_tokens=2000,
        )
        generated = {q.get("question_id", ""): q.get("sql", "") for q in plan.queries}

    engine = rt.db.get_bind()
    results: list[AnalyticsQuery] = []
    new: list[Discrepancy] = []
    for q in questions:
        sql = generated.get(q["id"]) or q["sql"]
        res = run_readonly(engine, sql)  # type: ignore[arg-type]
        if res.error is None and not set(q["columns"]) <= set(res.columns):
            res.error = f"expected columns {sorted(q['columns'])}, got {res.columns}"
        fallback = False
        if res.error and sql != q["sql"]:
            # Model SQL rejected or wrong shape: answer with the reviewed query instead.
            bad = res
            res = run_readonly(engine, q["sql"])  # type: ignore[arg-type]
            res.error = res.error or None
            fallback = True
            results.append(
                AnalyticsQuery(
                    question=q["question"],
                    sql=bad.sql,
                    error=bad.error,
                    finding="model SQL rejected; used reviewed query",
                )
            )
        finding, disc = _interpret(q["id"], res.rows) if res.error is None else (None, None)
        if disc:
            new.append(disc)
        results.append(
            AnalyticsQuery(
                question=q["question"] + (" (reviewed query)" if fallback else ""),
                sql=res.sql,
                rows=res.rows[:20],
                error=res.error,
                finding=finding,
            )
        )
    discrepancies = [
        *state.discrepancies,
        *[d for d in new if d.field not in {x.field for x in state.discrepancies}],
    ]
    return {"analytics": results, "discrepancies": discrepancies}


def _interpret(qid: str, rows: list[dict[str, Any]]) -> tuple[str, Discrepancy | None]:
    if qid == "document_reuse":
        others = sorted({str(r.get("customer_ref")) for r in rows})
        if not others:
            return "No other customer has used this identity document.", None
        return (
            f"The same identity document was used by {len(others)} other customer(s).",
            Discrepancy(
                field="identity_document.document_number_reused",
                severity=Severity.CRITICAL,
                kind="fraud_signal",
                values={"other_customers": others},
                explanation="The identity document number on file for this application was "
                "submitted by a different customer in another case. Suspected identity fraud.",
                policy_hint="suspected identity fraud mandatory escalation triggers",
            ),
        )
    if qid == "case_history":
        if not rows:
            return "No earlier cases for this customer.", None
        bad = [r for r in rows if r.get("status") in ("escalated", "rejected")]
        return (
            f"{len(rows)} earlier case(s); {len(bad)} escalated or rejected.",
            None,
        )
    if qid == "shared_address":
        n = int(rows[0]["n"]) if rows else 0
        if n < SHARED_ADDRESS_THRESHOLD:
            return f"{n} other customer(s) share this address.", None
        return (
            f"{n} other customers share this address.",
            Discrepancy(
                field="address.shared_by_other_customers",
                severity=Severity.MINOR,
                kind="pattern",
                values={"customers_at_address": n},
                explanation=f"{n} other customers are registered at the same address.",
                policy_hint="customer due diligence risk factors address",
            ),
        )
    return "", None


# ---------------------------------------------------------------- assessment


class AssessOut(BaseModel):
    risk_rating: str = Field(pattern="^(low|medium|high)$")
    decision: Decision
    summary: str
    citations: list[Citation]
    confidence: float = Field(ge=0, le=1)

    @field_validator("confidence", mode="before")
    @classmethod
    def _as_fraction(cls, v: Any) -> Any:
        """Accept a percentage (some models answer 85, 100 or "85%"): scale to 0-1."""
        if isinstance(v, str):
            text = v.strip().rstrip("%").strip()
            try:
                v = float(text)
            except ValueError:
                return v
        if isinstance(v, int | float) and not isinstance(v, bool) and 1 < v <= 100:
            return v / 100
        return v


_CITATION_RE = re.compile(r"\b[A-Z]{2,5}-\d{3}#\d+(?:\.\d+)*")


def _citations_from_text(text: str, passages: list[dict[str, Any]]) -> list[Citation]:
    """Policy sections named in ``text`` that are among the retrieved ``passages``."""
    by_id = {p["citation"]: p for p in passages}
    out: list[Citation] = []
    for ref in dict.fromkeys(m.rstrip(".") for m in _CITATION_RE.findall(text or "")):
        if ref in by_id:
            claim = by_id[ref].get("heading_path", "").split(" > ")[-1] or ref
            out.append(Citation(citation=ref, claim=claim))
    return out


def _rules_summary(state: InvestigationState, decision: Decision) -> str:
    if not state.discrepancies:
        return "All identity attributes match across the application, documents and CRM, and all documents are valid."
    parts = [f"{d.field.replace('_', ' ')}: {d.explanation}" for d in state.discrepancies]
    return (
        f"Found {len(parts)} issue(s): "
        + " ".join(parts)
        + f" Recommended decision: {decision.value.replace('_', ' ')}."
    )


def assess(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    discrepancies = state.discrepancies
    rules_risk = policy.risk_for(discrepancies)
    rules_dec = policy.rules_decision(discrepancies)
    retrieved = {p["citation"] for p in state.passages}
    guardrails: list[str] = []

    if state.config.assess_method == "llm":
        docs_view = [
            {
                "file": d.get("filename"),
                "type": d["doc_type"],
                "fields": {k: v.get("value") for k, v in d["fields"].items() if k != "mrz"},
                "failed_checks": [v["message"] for v in d["validation"] if not v["passed"]],
                "warnings": d.get("warnings", []),
            }
            for d in state.documents
        ]
        passages = (
            "\n\n".join(
                f"[{p['citation']}] {p['heading_path']}\n{p['text']}" for p in state.passages
            )
            or "(none found)"
        )
        user = prompts.ASSESS_USER.format(
            case_type=state.case_type,
            application_date=state.application_date,
            application=as_json(state.application),
            crm=as_json(state.crm_record),
            documents=as_json(docs_view),
            discrepancies=as_json([d.model_dump(exclude={"policy_hint"}) for d in discrepancies]),
            history=as_json(
                [
                    {"question": a.question, "finding": a.finding}
                    for a in state.analytics
                    if a.finding
                ]
            )
            or "[]",
            passages=passages,
        )
        if state.critique and state.critique.verdict == "revise":
            user += prompts.CRITIC_FEEDBACK.format(
                issues="\n".join(f"- [{i.check}] {i.message}" for i in state.critique.issues)
            )
        out = rt.llm.structured(
            Stage.ASSESS,
            [ChatMessage.system(prompts.ASSESS_SYSTEM), ChatMessage.user(user)],
            AssessOut,
            max_output_tokens=4000,
            vault=rt.vault(state),
        )
        decision, risk, summary, confidence = (
            out.decision,
            out.risk_rating,
            out.summary,
            out.confidence,
        )
        citations = []
        for c in out.citations:
            if c.citation in retrieved:
                citations.append(c)
            else:
                guardrails.append(f"dropped citation {c.citation}: not among retrieved passages")
        if not out.citations:
            # Small models often name the policy in the summary but leave the list empty.
            # Take only sections that were actually retrieved (RAG-4).
            citations = _citations_from_text(summary, state.passages)
            if citations:
                guardrails.append(
                    "citations taken from the summary: " + ", ".join(c.citation for c in citations)
                )
    else:
        decision, risk, confidence = rules_dec, rules_risk, 1.0
        summary = _rules_summary(state, rules_dec)
        citations = [
            Citation(citation=p["citation"], claim=p["heading_path"].split(" > ")[-1])
            for p in state.passages[:4]
        ]

    # ---- guardrails around model judgment ----
    if policy.must_escalate(discrepancies) and decision != Decision.ESCALATE:
        guardrails.append(
            f"decision {decision.value} overridden: mandatory escalation (ESC-005 1.1)"
        )
        decision = Decision.ESCALATE
    order = {"low": 0, "medium": 1, "high": 2}
    if order.get(risk, 0) < order[rules_risk]:
        guardrails.append(f"risk raised from {risk} to {rules_risk} (CDD-003 2)")
        risk = rules_risk
    if confidence < state.config.min_confidence and decision != Decision.ESCALATE:
        guardrails.append(
            f"confidence {confidence:.2f} below {state.config.min_confidence}: escalated (AG-5)"
        )
        decision = Decision.ESCALATE

    rec = Recommendation(
        risk_rating=risk,
        decision=decision,
        summary=summary,
        discrepancies=discrepancies,
        citations=citations,
        confidence=confidence,
        guardrails_applied=guardrails,
        policy_not_found=state.policy_not_found,
    )
    rt.case.risk_rating = risk
    return {"recommendation": rec}
