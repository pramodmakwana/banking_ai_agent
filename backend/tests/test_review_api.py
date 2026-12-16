"""Sign-in, agent runs and human review over HTTP (HR-1..HR-5, SEC-4, SEC-5). Needs Postgres."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from evals.agent_system import render_document
from evals.dataset import load_golden

pytestmark = pytest.mark.db


def _case_from_golden(api: TestClient, h: dict[str, str], key: str) -> dict[str, Any]:
    from app.db.session import get_sessionmaker
    from evals.agent_system import seed_crm

    g = next(c for c in load_golden("v1") if c.case_key == key)
    with get_sessionmaker()() as db:
        seed_crm(db, g.crm_record)
        db.commit()
    case = api.post(
        "/api/v1/cases",
        json={
            "reference": f"T-{key}",
            "case_type": g.case_type,
            "customer_ref": g.crm_record.get("customer_id"),
            "application_date": g.application_date,
            "application": g.application,
        },
        headers=h,
    ).json()
    for d in g.documents:
        pdf = render_document(d.doc_type, d.fields, d.extra_text, d.tamper_mrz)
        r = api.post(
            f"/api/v1/cases/{case['id']}/documents",
            files={"file": (d.fixture, pdf, "application/pdf")},
            headers=h,
        )
        assert r.status_code == 201, r.text
    return case


def test_login_and_roles(api: TestClient) -> None:
    assert (
        api.post(
            "/api/v1/auth/login", json={"email": "analyst@test.example", "password": "nope"}
        ).status_code
        == 401
    )
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    assert api.get("/api/v1/auth/me", headers=h).json()["role"] == "analyst"
    assert (
        api.get("/api/v1/cases", headers={"Authorization": "Bearer forged.token"}).status_code
        == 401
    )


def test_document_links_are_signed(api: TestClient) -> None:
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    case = _case_from_golden(api, h, "IDM-CLEAN-1")
    docs = api.get(f"/api/v1/cases/{case['id']}/documents", headers=h).json()
    url = docs[0]["url"]
    assert api.get(url).status_code == 200
    assert api.get(url.split("?")[0]).status_code == 403


def test_review_flow_executes_only_after_approval(api: TestClient) -> None:
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    case = _case_from_golden(api, h, "IDM-NAME-1")
    run = api.post(f"/api/v1/cases/{case['id']}/runs", json={}, headers=h)
    assert run.status_code == 201, run.text
    run = run.json()
    assert run["status"] == "awaiting_review"
    assert run["recommendation"]["decision"] == "request_documents"

    detail = api.get(f"/api/v1/runs/{run['id']}", headers=h).json()
    assert [s["node"] for s in detail["trace"]][-1] == "await_review"
    actions = {a["tool_name"]: a for a in detail["actions"]}
    assert set(actions) == {"document_request.send", "case.set_status", "case.add_note"}
    assert all(a["status"] == "proposed" for a in actions.values())
    assert api.get(f"/api/v1/cases/{case['id']}/notes", headers=h).json() == []

    note = actions["case.add_note"]
    edited = api.patch(
        f"/api/v1/actions/{note['id']}",
        json={"arguments": {"body": "Requested a fresh utility bill."}},
        headers=h,
    )
    assert edited.status_code == 200, edited.text
    assert (
        api.post(f"/api/v1/actions/{note['id']}/approve", json={}, headers=h).json()["status"]
        == "executed"
    )
    notes = api.get(f"/api/v1/cases/{case['id']}/notes", headers=h).json()
    assert [n["body"] for n in notes] == ["Requested a fresh utility bill."]

    sent = api.post(
        f"/api/v1/actions/{actions['document_request.send']['id']}/approve", json={}, headers=h
    ).json()
    assert sent["status"] == "executed", sent
    # Approving twice is refused.
    again = api.post(
        f"/api/v1/actions/{actions['document_request.send']['id']}/approve", json={}, headers=h
    )
    assert again.status_code == 409
    rej = api.post(
        f"/api/v1/actions/{actions['case.set_status']['id']}/reject",
        json={"reason": "keep open"},
        headers=h,
    )
    assert rej.json()["status"] == "rejected"

    final = api.get(f"/api/v1/runs/{run['id']}", headers=h).json()
    assert final["status"] == "completed"
    events = [
        e["event_type"] for e in api.get(f"/api/v1/cases/{case['id']}/audit", headers=h).json()
    ]
    for expected in [
        "action.proposed",
        "action.edited",
        "action.approved",
        "action.executed",
        "action.rejected",
    ]:
        assert expected in events


def test_four_eyes_on_high_risk_case(api: TestClient) -> None:
    a1 = api.headers_for("analyst")  # type: ignore[attr-defined]
    a2 = api.headers_for("analyst2")  # type: ignore[attr-defined]
    comp = api.headers_for("compliance")  # type: ignore[attr-defined]
    case = _case_from_golden(api, a1, "IDM-DOB-1")
    run = api.post(f"/api/v1/cases/{case['id']}/runs", json={}, headers=a1).json()
    assert run["recommendation"]["decision"] == "escalate"
    acts = api.get(f"/api/v1/cases/{case['id']}/actions", headers=a1).json()
    status_action = next(a for a in acts if a["tool_name"] == "case.set_status")
    assert status_action["approvals_required"] == 2

    first = api.post(f"/api/v1/actions/{status_action['id']}/approve", json={}, headers=a1).json()
    assert first["status"] == "proposed" and len(first["approvals"]) == 1
    same = api.post(f"/api/v1/actions/{status_action['id']}/approve", json={}, headers=a1)
    assert same.status_code == 409
    second = api.post(f"/api/v1/actions/{status_action['id']}/approve", json={}, headers=a2).json()
    assert second["status"] == "executed"
    got = api.get(f"/api/v1/cases/{case['id']}", headers=comp).json()
    assert got["status"] == "escalated"


def test_feedback_and_replay(api: TestClient) -> None:
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    case = _case_from_golden(api, h, "IDM-ADDR-1")
    run = api.post(f"/api/v1/cases/{case['id']}/runs", json={}, headers=h).json()
    fb = api.post(
        f"/api/v1/cases/{case['id']}/feedback",
        json={
            "target": "decision",
            "path": "recommendation.decision",
            "original_value": run["recommendation"]["decision"],
            "corrected_value": "escalate",
            "comment": "address is in a high-risk area",
        },
        headers=h,
    )
    assert fb.status_code == 201
    replay = api.post(f"/api/v1/runs/{run['id']}/replay", json={"from_node": "assess"}, headers=h)
    assert replay.status_code == 201, replay.text
    assert replay.json()["replay_of_id"] == run["id"]
    bad = api.post(f"/api/v1/runs/{run['id']}/replay", json={"from_node": "nope"}, headers=h)
    assert bad.status_code == 422


def test_celery_mode_queues_then_worker_runs(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WORKER_MODE=celery: the API only queues the run; the worker task executes it."""
    from app import worker
    from app.core.config import get_settings

    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    case = _case_from_golden(api, h, "EXP-POA-1")
    monkeypatch.setenv("WORKER_MODE", "celery")
    get_settings.cache_clear()
    queued: list[str] = []
    monkeypatch.setattr(worker.investigate, "delay", lambda run_id: queued.append(run_id))

    run = api.post(f"/api/v1/cases/{case['id']}/runs", json={}, headers=h).json()
    assert queued == [run["id"]] and run["status"] == "queued"

    assert worker.investigate.run(run["id"]) == "awaiting_review"
    detail = api.get(f"/api/v1/runs/{run['id']}", headers=h).json()
    assert detail["status"] == "awaiting_review" and detail["actions"]
    # Redelivery of the same message does not run the case twice.
    assert worker.investigate.run(run["id"]) == "awaiting_review"
