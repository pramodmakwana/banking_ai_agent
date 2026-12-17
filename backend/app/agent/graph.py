"""The supervisor: a deterministic LangGraph over shared case state (AG-1, AG-4, AG-5).

Five agents own the work nodes (see ``app.agent.agents``); none of them calls another.
The supervisor routes between them, checkpoints every step, loops from the critic back
to investigation a bounded number of times, pauses for human review, and fails safe
to a human on any error or limit breach:

    intake -> extract -> cross_check -> analytics -> retrieve_policy -> assess
           -> propose_actions -> critic --(revise, retries left)--> assess
                                        --(pass or repaired)------> await_review
    (after review) execute -> close

Every node's output state is checkpointed, so a run can pause, resume, and be
replayed from any node with a different model or prompt (ES-4).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from langgraph.graph import END, START, StateGraph
from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agents import (
    NODE_TO_AGENT,
    action_integration,
    document_intelligence,
    investigation,
    policy_rag,
)
from app.agent.agents import critic as critic_agent
from app.agent.runtime import AgentLimitExceeded
from app.agent.state import (
    AgentConfig,
    Decision,
    InvestigationState,
    Recommendation,
)
from app.audit import service as audit
from app.core.context import case_id_var, trace_id_var
from app.db.models import (
    ActionStatus,
    ActorType,
    AgentRun,
    Case,
    CaseStatus,
    GraphCheckpoint,
    ProposedAction,
)
from app.llm.client import LLMClient
from app.llm.usage import UsageTracker, current_tracker
from app.rag.search import PolicySearch
from app.security.pii import PiiKind, PiiVault
from app.tools.base import Actor
from app.tools.executor import ToolExecutor

log = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

NODES = [
    "intake",
    "extract",
    "cross_check",
    "analytics",
    "retrieve_policy",
    "assess",
    "propose_actions",
    "critic",
    "await_review",
]
COMPLETION_NODES = ["execute", "close"]

# Fields that hold personal data wherever they appear: application, CRM record,
# owners, extracted document fields and tool arguments.
_PII_FIELDS: tuple[tuple[str, PiiKind], ...] = (
    ("full_name", PiiKind.NAME),
    ("date_of_birth", PiiKind.DOB),
    ("document_number", PiiKind.DOC_NUMBER),
    ("address", PiiKind.ADDRESS),
    ("email", PiiKind.EMAIL),
    ("phone", PiiKind.PHONE),
)

__all__ = ["COMPLETION_NODES", "NODES", "AgentLimitExceeded", "Investigator"]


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
        run = self.enqueue(case, replay_of=replay_of)
        return self.run_queued(run)

    def enqueue(self, case: Case, *, replay_of: AgentRun | None = None) -> AgentRun:
        """Create the run without executing it; a worker picks it up (``run_queued``)."""
        run = AgentRun(
            case_id=case.id,
            trace_id=uuid.uuid4().hex,
            config=self.config.model_dump(),
            status="queued",
            replay_of_id=replay_of.id if replay_of else None,
        )
        self.db.add(run)
        self.db.flush()
        case.status = CaseStatus.IN_PROGRESS.value
        return run

    def run_queued(self, run: AgentRun) -> AgentRun:
        if run.status != "queued":
            raise ValueError(f"run {run.id} is {run.status}, not queued")
        case = self.db.get(Case, run.case_id)
        assert case is not None
        run.status = "running"
        state = InvestigationState(case_id=str(case.id), run_id=str(run.id), config=self.config)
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
        self.vault(state)  # register the application's PII before any tool runs (SEC-1)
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
                # Langfuse groups all runs of one case as a session.
                span.set_attribute("langfuse.trace.name", f"investigate {case.case_type}")
                span.set_attribute("langfuse.session.id", str(case.id))
                span.set_attribute("langfuse.observation.type", "chain")
                span.set_attribute("langfuse.trace.metadata.case_type", case.case_type)
                span.set_attribute("langfuse.trace.metadata.run_id", str(run.id))
                span.set_attribute(
                    "langfuse.trace.metadata.replay", "true" if self._replay else "false"
                )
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
        if "critic" in names:  # the critic can send work back to assess, so it must exist
            names = [n for n in nodes if n in names or n in ("assess", "propose_actions")]
        for name in names:
            graph.add_node(name, self._wrap(name, getattr(self, f"node_{name}")))  # type: ignore[call-overload]
        graph.add_node("fail_safe", self._wrap("fail_safe", self.node_fail_safe))  # type: ignore[call-overload]
        graph.add_edge(START, start)
        for current, nxt in zip(names, [*names[1:], END], strict=True):
            targets = [nxt, "fail_safe"]
            if current == "critic":
                targets.append("assess")
            graph.add_conditional_edges(
                current, lambda s, c=current, n=nxt: self.route(c, n, s), targets
            )
        graph.add_edge("fail_safe", END)
        return graph.compile()

    @staticmethod
    def route(current: str, default_next: str, state: InvestigationState) -> str:
        """The supervisor's routing rule: deterministic, auditable, testable."""
        if state.status == "failed":
            return "fail_safe"
        if (
            current == "critic"
            and state.critique is not None
            and state.critique.verdict == "revise"
        ):
            return "assess"  # back to the Investigation agent with the critic's feedback
        return default_next

    def _wrap(
        self, name: str, fn: Callable[[InvestigationState], dict[str, Any]]
    ) -> Callable[[InvestigationState], dict[str, Any]]:
        def node(state: InvestigationState) -> dict[str, Any]:
            step = state.step + 1
            with tracer.start_as_current_span(f"agent.node.{name}") as span:
                span.set_attribute("agent", NODE_TO_AGENT.get(name, "supervisor"))
                span.set_attribute("langfuse.observation.type", "agent")
                span.set_attribute(
                    "langfuse.observation.metadata.agent", NODE_TO_AGENT.get(name, "supervisor")
                )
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
                payload={
                    "step": step,
                    "status": new_state.status,
                    "agent": NODE_TO_AGENT.get(name, "supervisor"),
                },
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
        """The case's PII vault, holding every sensitive value known so far (SEC-1, SEC-2).

        Registering a value also adds it to the process-wide list that ``scrub_text``
        removes from logs and the audit trail, so the vault must know a value before
        anything containing it is written. It is created when the run starts and topped
        up on every call: tool results (CRM record, registry owners, extracted documents)
        add new values as the investigation goes on. ``register`` is idempotent.
        """
        if self._vault is None:
            self._vault = PiiVault()
        v = self._vault
        app = state.application or (self._case.application if self._case else None) or {}
        crm = state.crm_record or {}
        for src in (app, crm):
            for fname, kind in _PII_FIELDS:
                val = src.get(fname)
                if val:
                    v.register(str(val), kind)
        # Owners and UBOs are screened by name and date of birth too (SAN-007 1.1).
        people = [*app.get("owners", []), *(state.registry_record or {}).get("shareholders", [])]
        for person in people:
            if not isinstance(person, dict):
                continue
            for fname, kind in (*_PII_FIELDS, ("name", PiiKind.NAME)):
                val = person.get(fname)
                if val:
                    v.register(str(val), kind)
        for doc in state.documents:
            for fname, kind in _PII_FIELDS:
                val = (doc.get("fields", {}).get(fname) or {}).get("value")
                if val:
                    v.register(str(val), kind)
        return v

    def tool(
        self,
        state: InvestigationState,
        name: str,
        args: dict[str, Any],
        rationale: str | None = None,
    ) -> dict[str, Any]:
        if state.tool_calls >= state.config.max_tool_calls:
            raise AgentLimitExceeded(f"tool call limit {state.config.max_tool_calls} reached")
        # The executor writes the arguments to tool_calls and the audit log, which
        # scrub only values the vault already knows. Register them first (SEC-6).
        vault = self.vault(state)
        for fname, kind in _PII_FIELDS:
            val = args.get(fname)
            if isinstance(val, str) and val:
                vault.register(val, kind)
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

    # ================= nodes (each owned by one agent, see app.agent.agents) =================

    def node_intake(self, state: InvestigationState) -> dict[str, Any]:
        case = self.case
        update: dict[str, Any] = {
            "application": case.application or {},
            "application_date": str(case.application_date) if case.application_date else None,
            "case_type": case.case_type,
            "customer_ref": case.customer_ref,
        }
        if case.customer_ref:
            crm = self.tool(state, "crm.get_customer", {"customer_id": case.customer_ref})
            update["crm_record"] = crm["output"] if crm["status"] == "ok" else None
            if crm["status"] != "ok":
                update["errors"] = [*state.errors, f"crm lookup: {crm.get('error')}"]
            core = self.tool(
                state, "core_banking.get_customer_status", {"customer_id": case.customer_ref}
            )
            update["core_status"] = core["output"] if core["status"] == "ok" else None
        company_number = (case.application or {}).get("company_number")
        if company_number:
            reg = self.tool(state, "registry.get_company", {"company_number": company_number})
            update["registry_record"] = reg["output"] if reg["status"] == "ok" else None
            # Not found is a finding for the investigation (KYC-004), not a system error.
            if reg["status"] != "ok" and "404" not in str(reg.get("error")):
                update["errors"] = [
                    *update.get("errors", state.errors),
                    f"registry lookup: {reg.get('error')}",
                ]
        update["tool_calls"] = state.tool_calls
        return update

    def node_extract(self, state: InvestigationState) -> dict[str, Any]:
        return document_intelligence.extract(self, state)

    def node_cross_check(self, state: InvestigationState) -> dict[str, Any]:
        return investigation.cross_check(self, state)

    def node_analytics(self, state: InvestigationState) -> dict[str, Any]:
        return investigation.analytics(self, state)

    def node_retrieve_policy(self, state: InvestigationState) -> dict[str, Any]:
        return policy_rag.retrieve(self, state)

    def node_assess(self, state: InvestigationState) -> dict[str, Any]:
        return investigation.assess(self, state)

    def node_propose_actions(self, state: InvestigationState) -> dict[str, Any]:
        return action_integration.draft_actions(self, state)

    def node_critic(self, state: InvestigationState) -> dict[str, Any]:
        return critic_agent.critic(self, state)

    def node_await_review(self, state: InvestigationState) -> dict[str, Any]:
        """Checked drafts become proposals, and the graph pauses for a human (HR-2)."""
        rec = action_integration.register(self, state) if state.recommendation else None
        self.case.status = CaseStatus.AWAITING_REVIEW.value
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
                "critic": rec.critic_verdict if rec else None,
            },
        )
        return {"status": "awaiting_review", "recommendation": rec, "tool_calls": state.tool_calls}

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
