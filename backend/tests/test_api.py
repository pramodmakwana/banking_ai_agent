"""API and schema tests against a real Postgres with pgvector (skipped if unavailable)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.db


@pytest.fixture
def client(database_url: str) -> TestClient:
    from app.core.config import get_settings
    from app.db.session import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    from app.main import create_app

    return TestClient(create_app())


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    ready = client.get("/health/ready").json()
    assert ready["database"] == "ok" and ready["pgvector"] != "missing"


def test_create_case_writes_scrubbed_audit_event(api: TestClient) -> None:
    client = api
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    assert client.get("/api/v1/cases").status_code == 401
    resp = client.post(
        "/api/v1/cases",
        json={
            "reference": "ONB-TEST-0001",
            "case_type": "identity_mismatch",
            "customer_ref": "C-100",
            "application": {"full_name": "Synthetic Person"},
        },
        headers=h,
    )
    assert resp.status_code == 201, resp.text
    case_id = resp.json()["id"]
    assert resp.headers["x-trace-id"]

    events = client.get(f"/api/v1/cases/{case_id}/audit", headers=h).json()
    assert [e["event_type"] for e in events] == ["case.created"]
    assert events[0]["trace_id"]

    dup = client.post(
        "/api/v1/cases",
        json={"reference": "ONB-TEST-0001", "case_type": "identity_mismatch"},
        headers=h,
    )
    assert dup.status_code == 409


def test_audit_log_is_append_only(database_url: str) -> None:
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO audit_log (actor_type, event_type, payload) VALUES ('system','t','{}')"
            )
        )
    for stmt in ("UPDATE audit_log SET event_type = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
            conn.execute(text(stmt))


def test_queue_hides_eval_cases_by_default(api: TestClient) -> None:
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    for ref in ("ONB-REAL-1", "EVAL-x-IDM-1", "HIST-x-IDM-1-0"):
        assert (
            api.post(
                "/api/v1/cases",
                json={"reference": ref, "case_type": "identity_mismatch"},
                headers=h,
            ).status_code
            == 201
        )
    refs = {c["reference"] for c in api.get("/api/v1/cases", headers=h).json()}
    assert refs == {"ONB-REAL-1"}
    refs = {c["reference"] for c in api.get("/api/v1/cases?include_eval=true", headers=h).json()}
    assert refs == {"ONB-REAL-1", "EVAL-x-IDM-1", "HIST-x-IDM-1-0"}
