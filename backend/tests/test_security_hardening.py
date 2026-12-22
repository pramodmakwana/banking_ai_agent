"""Regression tests for the threat model findings TM-01 to TM-05 and the DAST findings."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from app.agent.factory import reviewer_config
from app.core.config import Settings
from app.documents.service import safe_filename
from app.documents.storage import LocalStorage


def _case(api, headers) -> str:
    body = {
        "reference": f"SEC-{uuid.uuid4().hex[:8]}",
        "case_type": "identity_mismatch",
        "application": {"full_name": "Test Person"},
    }
    return api.post("/api/v1/cases", json=body, headers=headers).json()["id"]


# ---- TM-01: bank systems need the service credential ----


@pytest.mark.parametrize("path", ["/mock/crm/customers/C-1", "/mock/tickets"])
def test_mock_systems_reject_calls_without_service_token(api, path) -> None:
    assert api.get(path).status_code == 401
    assert api.get(path, headers={"X-Service-Token": "guess"}).status_code == 401
    # A signed-in user is not a service: writes must go through an approved action.
    assert api.get(path, headers=api.headers_for("compliance")).status_code == 401


def test_mock_write_without_token_changes_nothing(api, database_url) -> None:
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mock_crm_customers (customer_id, full_name, kyc_status, segment, version) "
                "VALUES ('C-777', 'Test Person', 'failed', 'retail', 1)"
            )
        )
    r = api.patch(
        "/mock/crm/customers/C-777",
        json={"kyc_status": "verified"},
        headers={"Idempotency-Key": "k"},
    )
    assert r.status_code == 401
    with engine.connect() as conn:
        status = conn.execute(
            text("SELECT kyc_status FROM mock_crm_customers WHERE customer_id = 'C-777'")
        ).scalar()
    assert status == "failed"


# ---- TM-02: no default secret outside dev ----


@pytest.mark.parametrize("secret", ["dev-only-change-me", "short"])
def test_weak_auth_secret_stops_startup_outside_dev(secret) -> None:
    with pytest.raises(ValidationError, match="AUTH_SECRET"):
        Settings(_env_file=None, environment="production", auth_secret=secret)  # type: ignore[call-arg]


def test_strong_auth_secret_is_accepted() -> None:
    Settings(_env_file=None, environment="production", auth_secret="x" * 32)  # type: ignore[call-arg]


# ---- TM-03: reviewers cannot switch controls off ----


@pytest.mark.parametrize("key", ["screening_enabled", "min_confidence", "max_steps", "nonsense"])
def test_run_config_rejects_control_settings(api, key) -> None:
    h = api.headers_for("analyst")
    r = api.post(f"/api/v1/cases/{_case(api, h)}/runs", json={"config": {key: 0}}, headers=h)
    assert r.status_code == 422
    assert key in r.json()["detail"]


def test_replay_restores_screening_switched_off_in_an_old_run() -> None:
    cfg = reviewer_config({}, base={"screening_enabled": False, "assess_method": "rules"})
    assert cfg.screening_enabled is True
    assert cfg.assess_method == "rules"


# ---- TM-04: file names cannot choose a storage path ----


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("x/../../../escaped.txt", "escaped.txt"),
        ("..\\..\\evil.pdf", "evil.pdf"),
        ("..", "upload"),
        ("pass\x00port.pdf", "pass_port.pdf"),
        ("passport scan.pdf", "passport scan.pdf"),
    ],
)
def test_safe_filename(name, expected) -> None:
    assert safe_filename(name) == expected


def test_local_storage_stays_inside_its_folder(tmp_path) -> None:
    store = LocalStorage(tmp_path / "docs")
    for key in ("../out.txt", "cases/a/../../../out.txt", "/etc/passwd"):
        with pytest.raises(ValueError):
            store.put(key, b"x", "text/plain")
        with pytest.raises(ValueError):
            store.get(key)
    store.put("cases/a/ok.txt", b"x", "text/plain")
    assert store.get("cases/a/ok.txt") == b"x"


# ---- TM-05: failed sign-ins are recorded and limited ----


def test_failed_logins_are_audited_and_limited(api, database_url) -> None:
    email = f"{uuid.uuid4().hex}@test.example"
    codes = [
        api.post("/api/v1/auth/login", json={"email": email, "password": "bad"}).status_code
        for _ in range(12)
    ]
    assert codes == [401] * 10 + [429] * 2
    with create_engine(database_url).connect() as conn:
        rows = conn.execute(
            text("SELECT payload::text FROM audit_log WHERE event_type = 'user.login_failed'")
        ).scalars()
        assert all(email not in row for row in rows)
    api.headers_for("analyst")  # other accounts can still sign in


# ---- DAST: bad input is a 4xx and responses carry safe headers ----


def test_unstorable_text_is_a_client_error(api) -> None:
    h = api.headers_for("analyst")
    assert api.get("/api/v1/cases", params={"status": "\x00"}, headers=h).status_code == 422
    body = {"reference": "R" * 65, "case_type": "identity_mismatch"}
    assert api.post("/api/v1/cases", json=body, headers=h).status_code == 422


def test_attack_text_in_a_case_reference_is_only_text(api) -> None:
    """Backs the ZAP exceptions in .zap/api.conf (rules 6 and 40018 on POST /cases)."""
    h = api.headers_for("analyst")
    tag = uuid.uuid4().hex[:8]
    body = {"case_type": "identity_mismatch", "customer_ref": "C", "application": {}}
    body["application_date"] = "2026-01-01"
    attacks = ("' AND 1=1 -- ", "' AND 1=2 -- ", "'; DROP TABLE cases; --", "/../../etc/passwd")
    for ref in (tag + attack for attack in attacks):
        r = api.post("/api/v1/cases", json={**body, "reference": ref}, headers=h)
        assert (r.status_code, r.json()["reference"]) == (201, ref)
        assert (
            api.post("/api/v1/cases", json={**body, "reference": ref}, headers=h).status_code == 409
        )
    found = api.get("/api/v1/cases", params={"q": tag}, headers=h).json()
    assert len(found) == len(attacks)


def test_security_headers_and_agents_need_sign_in(api) -> None:
    r = api.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert api.get("/api/v1/agents").status_code == 401
