"""The investigation graph (AG-1) with persistence (AG-4), caps and fail-safe (AG-5).

intake -> extract -> cross_check -> retrieve_policy -> assess -> propose_actions -> await_review
                                                                        (after approval) execute -> close

Every node's output state is checkpointed, so a run can pause for review, resume,
and be replayed from any node with a different model or prompt (ES-4).
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from langgraph.graph import END, START, StateGraph
from opentelemetry import trace
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import policy, prompts
from app.agent.crosscheck import cross_check
from app.agent.state import (
    AgentConfig,
    Citation,
    Decision,
    InvestigationState,
    ProposedStep,
    Recommendation,
)
from app.audit import service as audit
from app.core.config import Stage
from app.core.context import case_id_var, trace_id_var
from app.db.models import (
    ActionStatus,
    ActorType,
    AgentRun,
    Case,
    CaseStatus,
    Document,
    GraphCheckpoint,
    ProposedAction,
)
from app.documents.service import analyze, stored_analysis
from app.llm.client import LLMClient
from app.llm.types import ChatMessage, ToolSpec
from app.llm.usage import UsageTracker, current_tracker
from app.rag.search import PolicySearch, SearchConfig
from app.security.pii import PiiKind, PiiVault
from app.tools.base import Actor
from app.tools.executor import ToolExecutor
from app.tools.registry import TOOLS

log = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

NODES = [
    "intake",
    "extract",
    "cross_check",
    "retrieve_policy",
    "assess",
    "propose_actions",
    "await_review",
]
COMPLETION_NODES = ["execute", "close"]


class AgentLimitExceeded(RuntimeError):
    pass


class _AssessOut(BaseModel):
    risk_rating: str = Field(pattern="^(low|medium|high)$")
    decision: Decision
    summary: str
    citations: list[Citation]
    confidence: float = Field(ge=0, le=1)


def _json(obj: Any) -> str:
    return json.dumps(obj, indent=1, default=str, ensure_ascii=False)


class Investigator:
    def __init__(
        self,
        db: Session,
        llm: LLMClient,
        executor: ToolExecutor,
        config: AgentConfig | None = None,
        search: PolicySearch | None = None,
    ) -> None:
        self.db = db
        self.llm = llm
        self.executor = executor
        self.config = config or AgentConfig()
        self.search = search or PolicySearch(db, llm)
        self._vault: PiiVault | None = None
        self._run: AgentRun | None = None
        self._case: Case | None = None

    # ================= public API =================

    def start(self, case: Case, *, replay_of: AgentRun | None = None) -> AgentRun:
        run = AgentRun(
            case_id=case.id,
            trace_id=uuid.uuid4().hex,
            config=self.config.model_dump(),
            status="running",
            replay_of_id=replay_of.id if replay_of else None,
        )
        self.db.add(run)
        self.db.flush()
        state = InvestigationState(case_id=str(case.id), run_id=str(run.id), config=self.config)
        case.status = CaseStatus.IN_PROGRESS.value
        return self._execute(run, case, state, start_node="intake", nodes=NODES)

    def replay(self, source: AgentRun, from_node: str) -> AgentRun:
        """Re-run ``source`` from ``from_node`` with this investigator's config (ES-4)."""
        if from_node not in NODES:
            raise ValueError(f"unknown node {from_node}")
        case = self.db.get(Case, source.case_id)
        assert case is not None
        index = NODES.index(from_node)
        state: InvestigationState
        if index == 0:
            state = InvestigationState(case_id=str(case.id), run_id="", config=self.config)
        else:
            prev = self.db.scalar(
                select(GraphCheckpoint)
                .where(
                    GraphCheckpoint.run_id == source.id, GraphCheckpoint.node == NODES[index - 1]
                )
                .order_by(GraphCheckpoint.step.desc())
            )
            if prev is None:
                raise ValueError(f"no checkpoint before {from_node} in run {source.id}")
            state = InvestigationState.model_validate(prev.state)
        run = AgentRun(
            case_id=case.id,
            trace_id=uuid.uuid4().hex,
            config=self.config.model_dump(),
            status="running",
            replay_of_id=source.id,
            replay_from_node=from_node,
        )
        self.db.add(run)
        self.db.flush()
        state = state.model_copy(
            update={"run_id": str(run.id), "config": self.config, "status": "running"}
        )
        return self._execute(run, case, state, start_node=from_node, nodes=NODES, replay=True)

    def complete(self, run: AgentRun) -> AgentRun:
        """After review: execute approved actions and close the case."""
        case = self.db.get(Case, run.case_id)
        assert case is not None
        last = self.db.scalar(
            select(GraphCheckpoint)
            .where(GraphCheckpoint.run_id == run.id)
            .order_by(GraphCheckpoint.step.desc())
        )
        assert last is not None
        state = InvestigationState.model_validate(last.state)
        return self._execute(run, case, state, start_node="execute", nodes=COMPLETION_NODES)

    # ================= execution =================

    def _execute(
        self,
        run: AgentRun,
        case: Case,
        state: InvestigationState,
        *,
        start_node: str,
        nodes: list[str],
        replay: bool = False,
    ) -> AgentRun:
        self._run, self._case = run, case
        self._replay = replay
        outer = current_tracker.get()
        tracker = UsageTracker(budget_usd=outer.budget_usd if outer else None)
        if outer:
            tracker.calls.extend(outer.calls)  # earlier spend counts against the budget
        already = len(tracker.calls)
        t_usage = current_tracker.set(tracker)
        t_trace = trace_id_var.set(run.trace_id)
        t_case = case_id_var.set(str(case.id))
        started = time.perf_counter()
        try:
            graph = self._build(nodes, start_node)
            with tracer.start_as_current_span("agent.run") as span:
                span.set_attribute("case.id", str(case.id))
                span.set_attribute("run.id", str(run.id))
                final = graph.invoke(state, {"recursion_limit": self.config.max_steps + 5})
            result = InvestigationState.model_validate(final)
        finally:
            if outer:
                outer.calls.extend(tracker.calls[already:])
            tracker.calls = tracker.calls[already:]
            current_tracker.reset(t_usage)
            trace_id_var.reset(t_trace)
            case_id_var.reset(t_case)

        usage = tracker.total_usage
        run.steps = (run.steps or 0) + result.step - state.step
        run.input_tokens = (run.input_tokens or 0) + usage.input_tokens
        run.output_tokens = (run.output_tokens or 0) + usage.output_tokens
        run.cost_usd = (run.cost_usd or 0.0) + tracker.total_cost_usd
        run.latency_ms = (run.latency_ms or 0.0) + (time.perf_counter() - started) * 1000
        run.config = {**run.config, "usage_by_stage": tracker.by_stage()}
        if result.recommendation:
            run.recommendation = result.recommendation.model_dump(mode="json")
        run.status = result.status
        run.error = "; ".join(result.errors) or None
        if result.status in ("completed", "failed"):
            run.finished_at = datetime.now(UTC)
        self.db.flush()
        return run

    def _build(self, nodes: list[str], start: str) -> Any:
        graph = StateGraph(InvestigationState)
        names = nodes[nodes.index(start) :]
        for name in names:
            graph.add_node(name, self._wrap(name, getattr(self, f"node_{name}")))  # type: ignore[call-overload]
        graph.add_node("fail_safe", self._wrap("fail_safe", self.node_fail_safe))  # type: ignore[call-overload]
        graph.add_edge(START, names[0])
        for current, nxt in zip(names, [*names[1:], END], strict=True):
            graph.add_conditional_edges(
                current,
                lambda s, nxt=nxt: "fail_safe" if s.status == "failed" else nxt,
                [nxt, "fail_safe"],
            )
        graph.add_edge("fail_safe", END)
        return graph.compile()

    def _wrap(
        self, name: str, fn: Callable[[InvestigationState], dict[str, Any]]
    ) -> Callable[[InvestigationState], dict[str, Any]]:
        def node(state: InvestigationState) -> dict[str, Any]:
            step = state.step + 1
            with tracer.start_as_current_span(f"agent.node.{name}"):
                try:
                    if step > state.config.max_steps:
                        raise AgentLimitExceeded(f"step limit {state.config.max_steps} reached")
                    update = fn(state)
                except Exception as exc:  # fail safe to a human (AG-5)
                    if name == "fail_safe":
                        raise
                    log.exception("node failed", extra={"node": name})
                    update = {
                        "status": "failed",
                        "errors": [*state.errors, f"{name}: {type(exc).__name__}: {exc}"],
                    }
            update = {**update, "step": step, "trace": [*state.trace, name]}
            new_state = state.model_copy(update=update)
            assert self._run is not None
            self.db.add(
                GraphCheckpoint(
                    run_id=self._run.id,
                    step=step,
                    node=name,
                    state=new_state.model_dump(mode="json"),
                )
            )
            audit.record(
                self.db,
                event_type=f"agent.node.{name}",
                actor_type=ActorType.AGENT,
                actor_id=f"agent:{self._run.id}",
                case_id=self._run.case_id,
                run_id=self._run.id,
                payload={"step": step, "status": new_state.status},
            )
            self.db.flush()
            return update

        return node

    # ================= helpers =================

    @property
    def case(self) -> Case:
        assert self._case is not None
        return self._case

    @property
    def run_id(self) -> uuid.UUID:
        assert self._run is not None
        return self._run.id

    def vault(self, state: InvestigationState) -> PiiVault:
        if self._vault is None:
            v = PiiVault()
            app = state.application
            crm = state.crm_record or {}
            v.register_many(
                {
                    str(x): k
                    for x, k in [
                        (app.get("full_name"), PiiKind.NAME),
                        (crm.get("full_name"), PiiKind.NAME),
                        (app.get("date_of_birth"), PiiKind.DOB),
                        (crm.get("date_of_birth"), PiiKind.DOB),
                        (app.get("address"), PiiKind.ADDRESS),
                        (crm.get("address"), PiiKind.ADDRESS),
                        (crm.get("email"), PiiKind.EMAIL),
                    ]
                    if x
                }
            )
            for doc in state.documents:
                for fname, kind in (
                    ("full_name", PiiKind.NAME),
                    ("date_of_birth", PiiKind.DOB),
                    ("document_number", PiiKind.DOC_NUMBER),
                    ("address", PiiKind.ADDRESS),
                ):
                    val = (doc.get("fields", {}).get(fname) or {}).get("value")
                    if val:
                        v.register(str(val), kind)
            self._vault = v
        return self._vault

    def _tool(
        self,
        state: InvestigationState,
        name: str,
        args: dict[str, Any],
        rationale: str | None = None,
    ) -> dict[str, Any]:
        if state.tool_calls >= state.config.max_tool_calls:
            raise AgentLimitExceeded(f"tool call limit {state.config.max_tool_calls} reached")
        result = self.executor.execute(
            name,
            args,
            Actor.agent(self.run_id),
            case=self.case,
            run_id=self.run_id,
            step=state.step + 1,
            rationale=rationale,
        )
        state.tool_calls += 1  # local count; persisted via the node update
        return result.model_dump(mode="json")

    # ================= nodes =================

    def node_intake(self, state: InvestigationState) -> dict[str, Any]:
        case = self.case
        update: dict[str, Any] = {
            "application": case.application or {},
            "application_date": str(case.application_date) if case.application_date else None,
            "case_type": case.case_type,
            "customer_ref": case.customer_ref,
        }
        if case.customer_ref:
            crm = self._tool(state, "crm.get_customer", {"customer_id": case.customer_ref})
            update["crm_record"] = crm["output"] if crm["status"] == "ok" else None
            if crm["status"] != "ok":
                update["errors"] = [*state.errors, f"crm lookup: {crm.get('error')}"]
            core = self._tool(
                state, "core_banking.get_customer_status", {"customer_id": case.customer_ref}
            )
            update["core_status"] = core["output"] if core["status"] == "ok" else None
        update["tool_calls"] = state.tool_calls
        return update

    def node_extract(self, state: InvestigationState) -> dict[str, Any]:
        docs = list(
            self.db.scalars(
                select(Document)
                .where(Document.case_id == self.case.id)
                .order_by(Document.created_at)
            )
        )
        app_date = date.fromisoformat(state.application_date) if state.application_date else None
        out = []
        for doc in docs:
            stored = stored_analysis(doc)
            method = state.config.extraction_method
            pages = (doc.extracted_fields or {}).get("pages", [])
            # Re-analyse when the configured method differs from how the upload was processed.
            if pages and not stored.method.startswith(method):
                analysis = analyze(
                    pages,
                    method=method,
                    llm=self.llm,
                    application_date=app_date,
                    vault=self.vault(state),
                )
            else:
                analysis = stored
            out.append(
                {
                    "id": str(doc.id),
                    "filename": doc.filename,
                    "doc_type": analysis.classification.doc_type.value,
                    "classification_confidence": analysis.classification.confidence,
                    "fields": {k: f.model_dump() for k, f in analysis.fields.items()},
                    "validation": [v.model_dump() for v in analysis.validation],
                    "warnings": analysis.warnings,
                    "method": analysis.method,
                }
            )
        return {"documents": out}

    def node_cross_check(self, state: InvestigationState) -> dict[str, Any]:
        app_date = date.fromisoformat(state.application_date) if state.application_date else None
        return {
            "discrepancies": cross_check(
                state.application, state.documents, state.crm_record, app_date
            )
        }

    def node_retrieve_policy(self, state: InvestigationState) -> dict[str, Any]:
        queries = [d.policy_hint for d in state.discrepancies if d.policy_hint]
        if not queries:
            queries = ["identity verification requirements name date of birth address match"]
        cfg = SearchConfig(
            k=state.config.rag_k,
            use_vector=state.config.rag_use_vector,
            min_similarity=state.config.rag_min_similarity,
        )
        seen: dict[str, dict[str, Any]] = {}
        not_found: list[str] = []
        for q in dict.fromkeys(queries):
            result = self.search.search(q, cfg)
            if not result.found:
                not_found.append(q)
                continue
            for p in result.passages[:3]:
                seen.setdefault(p.citation, p.model_dump())
        return {"passages": list(seen.values()), "policy_not_found": not_found}

    def node_assess(self, state: InvestigationState) -> dict[str, Any]:
        discrepancies = state.discrepancies
        rules_risk = policy.risk_for(discrepancies)
        rules_dec = policy.rules_decision(discrepancies)
        retrieved = {p["citation"] for p in state.passages}
        guardrails: list[str] = []

        if state.config.assess_method == "llm":
            vault = self.vault(state)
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
            out = self.llm.structured(
                Stage.ASSESS,
                [
                    ChatMessage.system(prompts.ASSESS_SYSTEM),
                    ChatMessage.user(
                        prompts.ASSESS_USER.format(
                            case_type=state.case_type,
                            application_date=state.application_date,
                            application=_json(state.application),
                            crm=_json(state.crm_record),
                            documents=_json(docs_view),
                            discrepancies=_json(
                                [d.model_dump(exclude={"policy_hint"}) for d in discrepancies]
                            ),
                            passages=passages,
                        )
                    ),
                ],
                _AssessOut,
                max_output_tokens=4000,
                vault=vault,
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
                    guardrails.append(
                        f"dropped citation {c.citation}: not among retrieved passages"
                    )
        else:
            decision, risk, confidence = rules_dec, rules_risk, 1.0
            summary = self._rules_summary(state, rules_dec)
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
        self.case.risk_rating = risk
        return {"recommendation": rec}

    def _rules_summary(self, state: InvestigationState, decision: Decision) -> str:
        if not state.discrepancies:
            return "All identity attributes match across the application, documents and CRM, and all documents are valid."
        parts = [f"{d.field.replace('_', ' ')}: {d.explanation}" for d in state.discrepancies]
        return (
            f"Found {len(parts)} issue(s): "
            + " ".join(parts)
            + f" Recommended decision: {decision.value.replace('_', ' ')}."
        )

    def node_propose_actions(self, state: InvestigationState) -> dict[str, Any]:
        rec = state.recommendation
        assert rec is not None
        steps: list[ProposedStep] = []
        guardrails = list(rec.guardrails_applied)

        if state.config.propose_method == "llm":
            steps = self._propose_with_tools(state, rec)
            if not steps:
                guardrails.append("model proposed no actions; used template actions")
        if not steps:
            for step in policy.template_actions(
                rec.decision, rec.discrepancies, state.customer_ref, rec.summary
            ):
                res = self._tool(state, step.tool, step.arguments, step.rationale)
                step.action_id = (
                    str(res.get("proposed_action_id")) if res.get("proposed_action_id") else None
                )
                steps.append(step)
        rec = rec.model_copy(update={"proposed_actions": steps, "guardrails_applied": guardrails})
        return {"recommendation": rec, "tool_calls": state.tool_calls}

    def _propose_with_tools(
        self, state: InvestigationState, rec: Recommendation
    ) -> list[ProposedStep]:
        tools = [
            ToolSpec(
                name=t.llm_name, description=t.description, parameters=t.json_schema(), kind=t.kind
            )
            for t in TOOLS.values()
            if t.name not in ("policy.search", "case.get_details")
        ]
        history = [
            ChatMessage.system(prompts.PROPOSE_SYSTEM),
            ChatMessage.user(
                prompts.PROPOSE_USER.format(
                    decision=rec.decision.value,
                    risk=rec.risk_rating,
                    customer_id=state.customer_ref,
                    summary=rec.summary,
                    discrepancies=_json(
                        [
                            {"field": d.field, "severity": d.severity, "explanation": d.explanation}
                            for d in rec.discrepancies
                        ]
                    ),
                    citations=", ".join(c.citation for c in rec.citations),
                )
            ),
        ]
        steps: list[ProposedStep] = []
        vault = self.vault(state)
        for _ in range(6):  # model turns
            resp = self.llm.chat(
                Stage.PROPOSE, history, tools=tools, max_output_tokens=3000, vault=vault
            )
            if not resp.tool_calls:
                break
            history.append(resp.to_assistant_message())
            for call in resp.tool_calls:
                result = self._tool(state, call.name, call.arguments, rationale=resp.text or None)
                if result["status"] == "proposed":
                    tool = TOOLS.get(call.name.replace("__", "."))
                    steps.append(
                        ProposedStep(
                            tool=tool.name if tool else call.name,
                            arguments=call.arguments,
                            rationale=resp.text or "",
                            action_id=str(result["proposed_action_id"]),
                        )
                    )
                history.append(
                    ChatMessage.tool_result(
                        call,
                        json.dumps(
                            {k: result.get(k) for k in ("status", "output", "error")}, default=str
                        )[:4000],
                    )
                )
        return steps

    def node_await_review(self, state: InvestigationState) -> dict[str, Any]:
        self.case.status = CaseStatus.AWAITING_REVIEW.value
        rec = state.recommendation
        audit.record(
            self.db,
            event_type="agent.recommendation",
            actor_type=ActorType.AGENT,
            actor_id=f"agent:{self.run_id}",
            case_id=self.case.id,
            run_id=self.run_id,
            payload={
                "decision": rec.decision.value if rec else None,
                "risk": rec.risk_rating if rec else None,
                "citations": [c.citation for c in rec.citations] if rec else [],
                "actions": [a.tool for a in rec.proposed_actions] if rec else [],
            },
        )
        return {"status": "awaiting_review"}

    def node_execute(self, state: InvestigationState) -> dict[str, Any]:
        """Approved actions are executed by the review service as the approver; here we
        only confirm nothing is still pending."""
        pending = self.db.scalars(
            select(ProposedAction).where(
                ProposedAction.run_id == self.run_id,
                ProposedAction.status == ActionStatus.PROPOSED.value,
            )
        ).all()
        if pending:
            return {"status": "awaiting_review"}
        return {"status": "closing"}

    def node_close(self, state: InvestigationState) -> dict[str, Any]:
        if state.status == "awaiting_review":
            return {}
        # Every proposal has a decision. If none of them moved the case on, it goes
        # back to the reviewer's queue as work in progress.
        if self.case.status == CaseStatus.AWAITING_REVIEW.value:
            self.case.status = CaseStatus.IN_PROGRESS.value
        return {"status": "completed"}

    def node_fail_safe(self, state: InvestigationState) -> dict[str, Any]:
        """Any error or limit breach: escalate to a human with the error attached (AG-5, NF-11)."""
        reason = "; ".join(state.errors)[-900:] or "unknown error"
        self.executor.execute(
            "case.set_status",
            {"status": "escalated", "reason": f"Agent could not complete: {reason}"[:1000]},
            Actor.agent(self.run_id),
            case=self.case,
            run_id=self.run_id,
            rationale="Fail-safe escalation (AG-5)",
        )
        self.case.status = CaseStatus.AWAITING_REVIEW.value
        rec = state.recommendation or Recommendation(
            risk_rating="high",
            decision=Decision.ESCALATE,
            summary=f"The agent could not finish this case and escalated it. Error: {reason}",
            discrepancies=state.discrepancies,
            confidence=0.0,
        )
        rec = rec.model_copy(
            update={
                "decision": Decision.ESCALATE,
                "guardrails_applied": [*rec.guardrails_applied, "fail-safe escalation"],
            }
        )
        return {"status": "failed", "recommendation": rec}
