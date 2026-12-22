"""Investigation agent (AG-1..AG-6) end to end on golden cases. Needs Postgres."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.agent.graph import NODES, Investigator
from app.agent.state import AgentConfig, Decision, InvestigationState
from app.core.config import Settings, Stage
from app.db.models import AgentRun, AuditEvent, Case, GraphCheckpoint, ProposedAction
from app.llm.client import LLMClient
from app.llm.providers.fake import FakeProvider
from app.llm.types import ChatRequest, ChatResponse
from app.rag.search import PolicySearch
from app.tools.executor import ToolExecutor
from evals.agent_system import AgentSystem
from evals.dataset import load_golden

pytestmark = pytest.mark.db

RULES = AgentConfig(
    extraction_method="rules", assess_method="rules", propose_method="rules", rag_use_vector=False
)


@pytest.fixture
def sessions(database_url: str):
    from app.core.config import get_settings
    from app.db.session import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM reviewer_feedback; DELETE FROM proposed_actions; DELETE FROM tool_calls; "
                "DELETE FROM graph_checkpoints; DELETE FROM agent_runs; DELETE FROM case_notes; "
                "DELETE FROM documents; DELETE FROM cases; DELETE FROM mock_crm_customers; "
                "DELETE FROM idempotency_keys; DELETE FROM mock_document_requests"
            )
        )
    return sessionmaker(bind=engine, expire_on_commit=False)


def fake_llm(settings: Settings, handler=None) -> LLMClient:
    fake = FakeProvider(name="ollama", handler=handler)
    return LLMClient(
        settings, providers={"ollama": fake}, stage_targets={s: ("ollama", "m") for s in Stage}
    )


def golden(key: str):
    return next(c for c in load_golden("v1") if c.case_key == key)


def test_rules_agent_matches_golden(sessions, settings: Settings) -> None:
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t1")
    for key in ["IDM-CLEAN-1", "IDM-DOB-1", "EXP-POA-1", "MISS-POA-1", "ADV-INJ-1"]:
        case = golden(key)
        out = system(case)
        assert out.error is None, (key, out.error)
        assert out.decision == case.expected_decision, key
        assert sorted(out.proposed_actions) == sorted(case.expected_actions), key


def test_writes_are_proposed_never_executed(sessions, settings: Settings) -> None:
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t2")
    out = system(golden("EXP-POA-1"))
    with sessions() as db:
        actions = db.scalars(select(ProposedAction)).all()
        assert actions and all(a.status == "proposed" for a in actions)
        run = db.get(AgentRun, out.meta["run_id"])
        assert run is not None and run.status == "awaiting_review"
        case = db.get(Case, run.case_id)
        assert case is not None and case.status == "awaiting_review"
        nodes = [
            c.node
            for c in db.scalars(
                select(GraphCheckpoint)
                .where(GraphCheckpoint.run_id == run.id)
                .order_by(GraphCheckpoint.step)
            )
        ]
        assert nodes == NODES
        events = {
            e.event_type for e in db.scalars(select(AuditEvent).where(AuditEvent.run_id == run.id))
        }
        assert "agent.recommendation" in events and "action.proposed" in events


def test_llm_judgment_is_guarded(sessions, settings: Settings) -> None:
    """A model that approves a DOB mismatch and invents a citation is overruled (AG-4, RAG-4)."""

    def handler(req: ChatRequest) -> ChatResponse:
        if req.response_format and req.response_format.name == "AssessOut":
            body = {
                "risk_rating": "low",
                "decision": "approve",
                "summary": "Looks fine.",
                "citations": [{"citation": "MADE-UP#9.9", "claim": "anything goes"}],
                "confidence": 0.95,
            }
            return ChatResponse(provider="ollama", model=req.model, text=json.dumps(body))
        return ChatResponse(provider="ollama", model=req.model, text="")

    cfg = RULES.model_copy(update={"assess_method": "llm"})
    system = AgentSystem(cfg, sessions, fake_llm(settings, handler), tag="t3")
    out = system(golden("IDM-DOB-1"))
    assert out.decision is Decision.ESCALATE or out.decision.value == "escalate"
    assert "MADE-UP#9.9" not in out.cited_sections
    guardrails = " ".join(out.meta["guardrails"])
    assert "dropped citation MADE-UP#9.9" in guardrails
    assert "mandatory escalation" in guardrails
    assert "risk raised" in guardrails


def test_fail_safe_escalates(sessions, settings: Settings) -> None:
    class Broken(PolicySearch):
        def search(self, *a: Any, **k: Any):  # type: ignore[override]
            raise RuntimeError("search index unavailable")

    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t4")
    case = golden("IDM-CLEAN-1")
    with sessions() as db:
        from evals.agent_system import seed_crm

        seed_crm(db, case.crm_record)
        c = Case(
            reference="FAILSAFE-1",
            case_type=case.case_type,
            customer_ref=case.crm_record["customer_id"],
            application=case.application,
        )
        db.add(c)
        db.flush()
        inv = Investigator(
            db,
            system.llm,
            ToolExecutor(db, system.http, backoff_seconds=0),
            RULES,
            search=Broken(db, system.llm),
        )
        run = inv.start(c)
        assert run.status == "failed"
        assert run.recommendation and run.recommendation["decision"] == "escalate"
        assert "search index unavailable" in (run.error or "")
        proposals = db.scalars(select(ProposedAction).where(ProposedAction.run_id == run.id)).all()
        assert [p.arguments["status"] for p in proposals] == ["escalated"]
        assert (
            inv.route(
                "retrieve_policy",
                "assess",
                InvestigationState(case_id="x", run_id="y", status="failed"),
            )
            == "fail_safe"
        )


def test_replay_from_node_with_new_config(sessions, settings: Settings) -> None:
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t5")
    out = system(golden("IDM-ADDR-1"))
    with sessions() as db:
        source = db.get(AgentRun, out.meta["run_id"])
        assert source is not None
        cfg = RULES.model_copy(update={"min_confidence": 0.99})
        inv = Investigator(db, system.llm, ToolExecutor(db, system.http, backoff_seconds=0), cfg)
        replay = inv.replay(source, "assess")
        assert replay.replay_of_id == source.id and replay.replay_from_node == "assess"
        nodes = [
            c.node
            for c in db.scalars(
                select(GraphCheckpoint)
                .where(GraphCheckpoint.run_id == replay.id)
                .order_by(GraphCheckpoint.step)
            )
        ]
        assert nodes == ["assess", "propose_actions", "critic", "await_review"]
        assert replay.recommendation is not None
        assert replay.recommendation["decision"] == source.recommendation["decision"]  # type: ignore[index]


def test_analytics_finds_reused_document(sessions, settings: Settings) -> None:
    """Only a database query can find this: the passport was used by another customer."""
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t6")
    out = system(golden("DUP-DOC-1"))
    assert out.decision is not None and out.decision.value == "escalate"
    assert "identity_document.document_number_reused" in {d.field for d in out.discrepancies}
    sqls = [q["sql"] for q in out.meta["analytics"]]
    assert sqls and all(s.startswith("SELECT") and "LIMIT" in s for s in sqls)
    same = system(golden("HIST-SAME-1"))
    assert same.decision is not None and same.decision.value == "approve"


def test_model_sql_is_validated_and_falls_back(sessions, settings: Settings) -> None:
    """A model that writes a destructive query is refused; the reviewed query answers instead."""

    def handler(req: ChatRequest) -> ChatResponse:
        if req.response_format and req.response_format.name == "_SqlPlan":
            plan = {
                "queries": [
                    {"question_id": "document_reuse", "sql": "DELETE FROM cases"},
                    {"question_id": "case_history", "sql": "SELECT * FROM cases"},
                ]
            }
            return ChatResponse(provider="ollama", model=req.model, text=json.dumps(plan))
        return ChatResponse(provider="ollama", model=req.model, text="")

    cfg = RULES.model_copy(update={"analytics_method": "llm"})
    system = AgentSystem(cfg, sessions, fake_llm(settings, handler), tag="t7")
    out = system(golden("DUP-DOC-2"))
    errors = [q["error"] for q in out.meta["analytics"] if q["error"]]
    assert any("only SELECT" in e for e in errors)
    assert any("allow-list" in e for e in errors)
    assert "identity_document.document_number_reused" in {d.field for d in out.discrepancies}


def test_critic_sends_llm_draft_back_then_repairs(sessions, settings: Settings) -> None:
    """The model keeps inventing a date; the critic loops twice, then repairs and escalates."""
    calls = {"assess": 0}

    def handler(req: ChatRequest) -> ChatResponse:
        if req.response_format and req.response_format.name == "AssessOut":
            calls["assess"] += 1
            body = {
                "risk_rating": "medium",
                "decision": "request_documents",
                "summary": "The name differs. The customer was born on 1901-01-01.",
                "citations": [],
                "confidence": 0.9,
            }
            return ChatResponse(provider="ollama", model=req.model, text=json.dumps(body))
        return ChatResponse(provider="ollama", model=req.model, text="")

    cfg = RULES.model_copy(update={"assess_method": "llm", "max_critic_retries": 2})
    system = AgentSystem(cfg, sessions, fake_llm(settings, handler), tag="t8")
    out = system(golden("IDM-NAME-1"))
    assert calls["assess"] == 3  # first draft + two revisions
    assert out.meta["trace"].count("critic") == 3
    assert out.meta["critic"]["verdict"] == "repaired"
    assert out.decision is not None and out.decision.value == "escalate"
    assert any("critic:" in g for g in out.meta["guardrails"])


def golden_v2(key: str):
    return next(c for c in load_golden("v2") if c.case_key == key)


def test_phase2_case_types_end_to_end(sessions, settings: Settings) -> None:
    """Sanctions/PEP matches always escalate; income gaps hold; clean screening approves."""
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t9")
    for key in ["SAN-STRONG-1", "SAN-WEAK-2", "PEP-1", "SAN-CLEAR-1", "SOF-GAP-1", "SOF-DEP-1"]:
        case = golden_v2(key)
        out = system(case)
        assert out.error is None, (key, out.error)
        assert out.decision == case.expected_decision, key
        assert "sanctions.screen" in out.tool_calls, key
        assert not set(out.proposed_actions) & set(case.forbidden_actions), key


def test_screening_outage_is_never_a_clear(sessions, settings: Settings, monkeypatch) -> None:
    from app.agent.agents import investigation

    real = investigation.screen

    def broken(rt, state, update):
        rt.tool = lambda *a, **k: {"status": "error", "error": "list service down"}  # type: ignore[method-assign]
        return real(rt, state, update)

    monkeypatch.setattr(investigation, "screen", broken)
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t10")
    out = system(golden("IDM-CLEAN-1"))
    assert out.decision is not None and out.decision.value == "escalate"
    assert any(d.field == "screening.unavailable" for d in out.discrepancies)


def test_business_cases_end_to_end(sessions, settings: Settings) -> None:
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t11")
    for key in ["UBO-CLEAN-1", "UBO-UNDECL-1", "UBO-SANCO-1", "UBO-NOREG-1"]:
        case = next(c for c in load_golden("v3") if c.case_key == key)
        out = system(case)
        assert out.error is None, (key, out.error)
        assert out.decision == case.expected_decision, key
        assert sorted(d.field for d in out.discrepancies) == sorted(
            d.field for d in case.expected_discrepancies
        ), key


def test_audit_log_never_holds_raw_pii(sessions, settings: Settings, monkeypatch) -> None:
    """Screening arguments (name, date of birth) are scrubbed in the audit log (SEC-1, SEC-6).

    Regression: the vault used to be created lazily after screening had already run,
    so ``sanctions.screen`` arguments reached the audit log unscrubbed. The process-wide
    registry is cleared first so values registered by earlier tests cannot hide the leak.
    """
    from app.db.models import ToolCallRecord
    from app.security import pii

    monkeypatch.setattr(pii, "_registered_values", set())
    system = AgentSystem(RULES, sessions, fake_llm(settings), tag="t12")
    for key, version in [("IDM-CLEAN-1", "v1"), ("UBO-CLEAN-1", "v3")]:
        case = next(c for c in load_golden(version) if c.case_key == key)
        out = system(case)
        assert out.error is None, (key, out.error)
        assert "sanctions.screen" in out.tool_calls, key
        sensitive = [
            str(case.application[k])
            for k in ("full_name", "date_of_birth", "address")
            if case.application.get(k)
        ]
        sensitive += [
            str(o[k])
            for o in case.application.get("owners", [])
            for k in ("full_name", "date_of_birth")
            if o.get(k)
        ]
        assert sensitive, key
        with sessions() as db:
            run = db.get(AgentRun, out.meta["run_id"])
            assert run is not None
            events = db.scalars(select(AuditEvent).where(AuditEvent.case_id == run.case_id)).all()
            screened = [e for e in events if (e.payload or {}).get("tool") == "sanctions.screen"]
            assert screened, key
            audit_text = json.dumps([e.payload for e in events], default=str)
            leaked = [v for v in sensitive if v in audit_text]
            assert not leaked, (key, leaked)
            # The tool still received the real values: only the record is scrubbed.
            calls = db.scalars(
                select(ToolCallRecord).where(
                    ToolCallRecord.run_id == run.id,
                    ToolCallRecord.tool_name == "sanctions.screen",
                )
            ).all()
            assert calls and calls[0].status == "ok", key


def test_assess_accepts_confidence_as_percentage() -> None:
    """Some models answer confidence 0-100 (qwen2.5 returns 100); scale it to 0-1."""
    from pydantic import ValidationError

    from app.agent.agents.investigation import AssessOut

    base = {"risk_rating": "low", "decision": "approve", "summary": "s", "citations": []}
    assert AssessOut.model_validate({**base, "confidence": 100}).confidence == 1.0
    assert AssessOut.model_validate({**base, "confidence": 85}).confidence == 0.85
    assert AssessOut.model_validate({**base, "confidence": "90%"}).confidence == 0.9
    assert AssessOut.model_validate({**base, "confidence": 0.7}).confidence == 0.7
    assert AssessOut.model_validate({**base, "confidence": 1}).confidence == 1.0
    with pytest.raises(ValidationError):
        AssessOut.model_validate({**base, "confidence": 150})


def test_citations_recovered_from_summary_only_if_retrieved() -> None:
    """A model that names sections in its summary but returns no citations (RAG-4)."""
    from app.agent.agents.investigation import _citations_from_text

    passages = [
        {"citation": "KYC-001#3.3", "heading_path": "KYC-001 > 3 > Date of birth mismatch"},
        {"citation": "ESC-005#1.1", "heading_path": "ESC-005 > 1 > Mandatory escalation"},
    ]
    text = (
        "Escalate as per KYC-001#3.3 and ESC-005#1.1. See also AML-999#1.2, and again KYC-001#3.3."
    )
    got = _citations_from_text(text, passages)
    assert [c.citation for c in got] == ["KYC-001#3.3", "ESC-005#1.1"]
    assert got[0].claim == "Date of birth mismatch"
    assert _citations_from_text("no sections here", passages) == []


def test_demo_preparation_resumes_failed_cases(sessions) -> None:
    """AG-5, DEP: `seed --investigate` runs again only what has no finished agent run."""
    from app.db.models import AgentRun
    from app.seed import unfinished_cases

    with sessions() as db:
        runs = {"NB-2026-0001": ["failed"], "NB-2026-0002": ["failed", "awaiting_review"]}
        for reference in ["NB-2026-0001", "NB-2026-0002", "NB-2026-0003", "MY-OWN-CASE"]:
            case = Case(reference=reference, case_type="identity_mismatch", application={})
            db.add(case)
            db.flush()
            for status in runs.get(reference, []):
                db.add(AgentRun(case_id=case.id, status=status))
        db.flush()
        assert [c.reference for c in unfinished_cases(db)] == ["NB-2026-0001", "NB-2026-0003"]
        db.rollback()
