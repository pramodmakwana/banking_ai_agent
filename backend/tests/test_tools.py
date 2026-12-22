"""Tool executor and mock systems (AX-1..AX-6, SEC-4, SEC-8). Needs Postgres."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    AgentRun,
    AuditEvent,
    Case,
    MockCrmCustomer,
    ProposedAction,
    ToolCallRecord,
)
from app.tools.base import Actor
from app.tools.executor import ToolExecutor, recorded_responses

pytestmark = pytest.mark.db


@pytest.fixture
def app_client(database_url: str) -> TestClient:
    from app.core.config import get_settings
    from app.db.session import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    from app.main import create_app
    from app.mock_systems.service import service_headers

    client = TestClient(create_app(), base_url="http://testserver/mock", headers=service_headers())
    return client


@pytest.fixture
def db(database_url: str):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM proposed_actions; DELETE FROM tool_calls; DELETE FROM agent_runs; "
                "DELETE FROM case_notes; DELETE FROM cases; DELETE FROM mock_crm_customers; "
                "DELETE FROM idempotency_keys; DELETE FROM mock_document_requests"
            )
        )
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(
        MockCrmCustomer(
            customer_id="C-20001",
            full_name="Ada Quillfeather",
            date_of_birth=date(1991, 5, 4),
            address="1 Elm St",
        )
    )
    case = Case(
        reference=f"ONB-T-{uuid.uuid4().hex[:6]}",
        case_type="identity_mismatch",
        customer_ref="C-20001",
    )
    session.add(case)
    session.commit()
    yield session
    session.close()


def _case(db: Session) -> Case:
    return db.scalars(select(Case)).first()  # type: ignore[return-value]


def test_agent_read_runs_and_is_recorded(db: Session, app_client: TestClient) -> None:
    case = _case(db)
    run = AgentRun(case_id=case.id)
    db.add(run)
    db.flush()
    ex = ToolExecutor(db, app_client)
    res = ex.execute(
        "crm.get_customer",
        {"customer_id": "C-20001"},
        Actor.agent(run.id),
        case=case,
        run_id=run.id,
        step=1,
    )
    assert res.status == "ok" and res.output and res.output["full_name"] == "Ada Quillfeather"
    rec = db.scalars(select(ToolCallRecord).where(ToolCallRecord.run_id == run.id)).one()
    assert rec.kind == "read" and rec.response and rec.response["version"] == 1
    # Replay serves the recorded response without calling the system (ES-4).
    replay = ToolExecutor(db, http=None, recorded=recorded_responses(db, run.id))  # type: ignore[arg-type]
    again = replay.execute(
        "crm__get_customer", {"customer_id": "C-20001"}, Actor.agent(), case=case
    )
    assert again.output == res.output


def test_agent_write_becomes_a_proposal_once(db: Session, app_client: TestClient) -> None:
    case = _case(db)
    ex = ToolExecutor(db, app_client)
    args = {"customer_id": "C-20001", "full_name": "Ada Q. Feather"}
    first = ex.execute(
        "crm.update_customer", args, Actor.agent(), case=case, rationale="name change"
    )
    second = ex.execute("crm.update_customer", args, Actor.agent(), case=case)
    assert first.status == second.status == "proposed"
    assert first.proposed_action_id == second.proposed_action_id
    db.commit()
    crm = db.get(MockCrmCustomer, "C-20001")
    assert crm is not None and crm.full_name == "Ada Quillfeather"  # SEC-8: nothing changed


def test_invalid_input_is_rejected(db: Session, app_client: TestClient) -> None:
    res = ToolExecutor(db, app_client).execute(
        "crm.get_customer", {"customer_id": "DROP TABLE"}, Actor.agent()
    )
    assert res.status == "invalid"


def test_permissions_are_enforced_on_the_server(db: Session, app_client: TestClient) -> None:
    case = _case(db)
    ex = ToolExecutor(db, app_client)
    action = db.get(
        ProposedAction,
        ex.execute(
            "crm.update_customer",
            {"customer_id": "C-20001", "address": "2 Oak Rd"},
            Actor.agent(),
            case=case,
        ).proposed_action_id,
    )
    assert action is not None
    analyst = Actor.user("u-1", "analyst")
    assert ex.execute_approved(action, analyst, case).status == "denied"
    officer = Actor.user("u-2", "compliance")
    done = ex.execute_approved(action, officer, case)
    assert done.status == "ok" and done.output and done.output["address"] == "2 Oak Rd"
    # AX-5: executing the same approval again does not update twice.
    again = ex.execute_approved(action, officer, case)
    assert again.output and again.output["version"] == done.output["version"]
    db.commit()
    events = {
        e.event_type for e in db.scalars(select(AuditEvent).where(AuditEvent.case_id == case.id))
    }
    assert {"action.proposed", "tool.proposed", "tool.denied", "tool.ok"} <= events


def test_transient_failures_are_retried(db: Session, app_client: TestClient) -> None:
    calls = {"n": 0}
    original = app_client.request

    def flaky(method, url, **kw):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            kw.setdefault("headers", {})["X-Mock-Fail"] = "503"
        return original(method, url, **kw)

    app_client.request = flaky  # type: ignore[method-assign]
    res = ToolExecutor(db, app_client, backoff_seconds=0).execute(
        "crm.get_customer", {"customer_id": "C-20001"}, Actor.agent()
    )
    assert res.status == "ok" and calls["n"] == 2


def test_not_found_is_not_retried(db: Session, app_client: TestClient) -> None:
    res = ToolExecutor(db, app_client, backoff_seconds=0).execute(
        "crm.get_customer", {"customer_id": "C-99999"}, Actor.agent()
    )
    assert res.status == "error" and "404" in (res.error or "")


def test_sanctions_screening_weak_and_strong(app_client: TestClient) -> None:
    weak = app_client.get("/sanctions/screen", params={"full_name": "Viktor Morow"}).json()
    assert weak["hits"] and weak["hits"][0]["strength"] == "weak"
    strong = app_client.get(
        "/sanctions/screen",
        params={"full_name": "Viktor Aldane Morrow", "date_of_birth": "1961-02-09"},
    ).json()
    assert strong["hits"][0]["strength"] == "strong"
    clean = app_client.get("/sanctions/screen", params={"full_name": "Ada Quillfeather"}).json()
    assert clean["hits"] == []
    # A shared surname alone is not a match ("Rafe Hale" is a PEP alias).
    surname = app_client.get("/sanctions/screen", params={"full_name": "Bram Hale"}).json()
    assert surname["hits"] == []


def test_mcp_server_lists_every_tool() -> None:
    from app.mcp_server import build_server
    from app.tools.registry import TOOLS

    tools = asyncio.run(build_server().list_tools())
    assert {t.name for t in tools} == {t.llm_name for t in TOOLS.values()}
