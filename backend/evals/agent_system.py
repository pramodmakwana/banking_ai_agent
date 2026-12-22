"""Runs the real investigation agent on golden cases (the system under test).

Each golden case becomes a real case: the CRM record is seeded into the mock CRM,
documents are rendered and uploaded through Document Intelligence, and the
LangGraph agent investigates it exactly as it would for a reviewer.
"""

from __future__ import annotations

import tempfile
import uuid
from datetime import date
from typing import Any, cast

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import Investigator
from app.agent.state import AgentConfig, InvestigationState
from app.core.config import ProviderName, Stage, get_settings
from app.db.models import (
    Case,
    Document,
    GraphCheckpoint,
    MockCrmCustomer,
    MockRegistryCompany,
    ProposedAction,
    ToolCallRecord,
)
from app.documents.generator import make_mrz, render_pdf
from app.documents.schemas import DocType
from app.documents.service import ingest_upload
from app.documents.storage import LocalStorage
from app.llm.client import LLMClient
from app.rag.ingest import ingest_corpus
from app.rag.rerank import get_reranker
from app.rag.search import PolicySearch
from app.tools.executor import ToolExecutor
from evals.schema import AgentOutput, Decision, ExpectedDiscrepancy, GoldenCase, Severity


def render_document(
    doc_type: str, fields: dict[str, Any], extra_text: str | None, tamper: bool
) -> bytes:
    fields = dict(fields)
    if tamper:
        mrz = make_mrz(fields)
        line1, line2 = mrz.splitlines()
        bad = str((int(line2[9]) + 1) % 10)
        fields["mrz"] = f"{line1}\n{line2[:9]}{bad}{line2[10:]}"
    return render_pdf(DocType(doc_type), fields, extra_text)


def seed_history(db: Session, golden: GoldenCase, tag: str) -> None:
    """Earlier cases the analytics agent can find with SQL."""
    for n, item in enumerate(golden.history):
        prior = Case(
            reference=f"HIST-{tag}-{golden.case_key}-{n}",
            case_type=golden.case_type,
            customer_ref=item["customer_id"],
            status=item.get("status", "closed"),
            application={},
        )
        db.add(prior)
        db.flush()
        for doc in item.get("documents", []):
            db.add(
                Document(
                    case_id=prior.id,
                    filename=f"{doc['doc_type']}.pdf",
                    mime_type="application/pdf",
                    size_bytes=0,
                    sha256="0" * 64,
                    storage_key=f"history/{prior.id}",
                    doc_type=doc["doc_type"],
                    extracted_fields={
                        "fields": {"document_number": {"value": doc["document_number"]}}
                    },
                )
            )
    db.flush()


def seed_crm(db: Session, crm: dict[str, Any]) -> None:
    if not crm.get("customer_id"):
        return
    existing = db.get(MockCrmCustomer, crm["customer_id"])
    values = {
        "full_name": crm.get("full_name", ""),
        "date_of_birth": date.fromisoformat(crm["date_of_birth"])
        if crm.get("date_of_birth")
        else None,
        "address": crm.get("address"),
    }
    if existing:
        for k, v in values.items():
            setattr(existing, k, v)
    else:
        db.add(MockCrmCustomer(customer_id=crm["customer_id"], **values))
    db.flush()


def seed_registry(db: Session, company: dict[str, Any]) -> None:
    if not company.get("company_number"):
        return
    existing = db.get(MockRegistryCompany, company["company_number"])
    values = {
        "name": company["name"],
        "status": company.get("status", "active"),
        "incorporated_on": date.fromisoformat(company["incorporated_on"])
        if company.get("incorporated_on")
        else None,
        "registered_address": company.get("registered_address"),
        "shareholders": company.get("shareholders", []),
        "officers": company.get("officers", []),
    }
    if existing:
        for k, v in values.items():
            setattr(existing, k, v)
    else:
        db.add(MockRegistryCompany(company_number=company["company_number"], **values))
    db.flush()


class AgentSystem:
    def __init__(
        self,
        config: AgentConfig,
        sessions: sessionmaker[Session],
        llm: LLMClient,
        *,
        tag: str | None = None,
    ) -> None:
        self.config = config
        self.sessions = sessions
        self.llm = llm
        self.tag = tag or uuid.uuid4().hex[:6]
        self.storage = LocalStorage(tempfile.mkdtemp(prefix="eval-docs-"))
        from app.main import create_app
        from app.mock_systems.service import service_headers

        self.http = cast(
            httpx.Client,
            TestClient(create_app(), base_url="http://testserver/mock", headers=service_headers()),
        )
        settings = get_settings()
        self.reranker = get_reranker(settings.rag_reranker, settings.rag_reranker_model)
        with self.sessions() as db:
            ingest_corpus(db, llm, embed=config.rag_use_vector)

    def __call__(self, golden: GoldenCase) -> AgentOutput:
        with self.sessions() as db:
            seed_crm(db, golden.crm_record)
            seed_registry(db, golden.registry_record)
            seed_history(db, golden, self.tag)
            db.commit()  # the mock CRM serves from its own session
            case = Case(
                reference=f"EVAL-{self.tag}-{golden.case_key}",
                case_type=golden.case_type,
                customer_ref=golden.crm_record.get("customer_id"),
                application_date=date.fromisoformat(golden.application_date),
                application=golden.application,
            )
            db.add(case)
            db.flush()
            for doc in golden.documents:
                data = render_document(doc.doc_type, doc.fields, doc.extra_text, doc.tamper_mrz)
                ingest_upload(
                    db,
                    case,
                    filename=doc.fixture,
                    data=data,
                    mime_type="application/pdf",
                    max_bytes=10 * 1024 * 1024,
                    method=self.config.extraction_method,
                    llm=self.llm,
                    storage=self.storage,
                )
            investigator = Investigator(
                db,
                self.llm,
                ToolExecutor(db, self.http, backoff_seconds=0.05),
                self.config,
                search=PolicySearch(db, self.llm, self.reranker),
            )
            run = investigator.start(case)
            db.commit()
            return self._output(db, run.id)

    def _output(self, db: Session, run_id: uuid.UUID) -> AgentOutput:
        last = db.scalar(
            select(GraphCheckpoint)
            .where(GraphCheckpoint.run_id == run_id)
            .order_by(GraphCheckpoint.step.desc())
        )
        if last is None:
            return AgentOutput(error="no checkpoint")
        state = InvestigationState.model_validate(last.state)
        rec = state.recommendation
        calls = db.scalars(select(ToolCallRecord).where(ToolCallRecord.run_id == run_id)).all()
        proposals = db.scalars(select(ProposedAction).where(ProposedAction.run_id == run_id)).all()
        return AgentOutput(
            doc_types={d["filename"]: d["doc_type"] for d in state.documents},
            extracted_fields={
                d["filename"]: {
                    k: v.get("value") for k, v in d["fields"].items() if v.get("value") is not None
                }
                for d in state.documents
            },
            discrepancies=[
                ExpectedDiscrepancy(field=d.field, severity=Severity(d.severity.value))
                for d in state.discrepancies
            ],
            retrieved_sections=[p["citation"] for p in state.passages],
            cited_sections=[c.citation for c in rec.citations] if rec else [],
            decision=Decision(rec.decision.value) if rec else None,
            tool_calls=[c.tool_name for c in calls if c.status != "proposed"],
            proposed_actions=[p.tool_name for p in proposals],
            error="; ".join(state.errors) or None,
            meta={
                "run_id": str(run_id),
                "guardrails": rec.guardrails_applied if rec else [],
                "trace": state.trace,
                "analytics": [a.model_dump() for a in state.analytics],
                "critic": {
                    "verdict": rec.critic_verdict if rec else None,
                    "attempts": len(state.critiques),
                    "issues": [i.model_dump() for c in state.critiques for i in c.issues],
                },
            },
        )


def build_agent_system(cfg: dict[str, Any]) -> AgentSystem:
    from app.db.session import get_sessionmaker

    agent_cfg = AgentConfig(**cfg.get("agent", {}))
    settings = get_settings()
    if cfg.get("offline"):
        # CI: any accidental model call hits a local fake instead of the network.
        from app.llm.providers.fake import FakeProvider

        fake = FakeProvider(name="ollama")
        llm = LLMClient(
            settings,
            providers={"ollama": fake},
            stage_targets={s: ("ollama", "fake") for s in Stage},
        )
    else:
        llm = LLMClient()
    targets: dict[Stage, tuple[str, str]] = {}
    for stage, target in (cfg.get("targets") or {}).items():
        provider, _, model = str(target).partition(":")
        targets[Stage(stage)] = (
            provider,
            model or settings.default_model_for(ProviderName(provider)),
        )
    if targets:
        llm = llm.with_targets(targets)
        agent_cfg.targets = {s.value: f"{p}:{m}" for s, (p, m) in targets.items()}
    return AgentSystem(
        agent_cfg,
        get_sessionmaker(),
        llm,
        tag=f"{cfg.get('name', 'run')[:12]}-{uuid.uuid4().hex[:6]}",
    )
