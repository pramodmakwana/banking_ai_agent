from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import OperationalError

from app.core.config import Settings

_engines: set[Engine] = set()


@event.listens_for(Engine, "engine_connect")
def _remember_engine(conn) -> None:
    _engines.add(conn.engine)


@pytest.fixture(autouse=True)
def _close_database_connections() -> Iterator[None]:
    """Each test makes its own engines. Their idle connections would add up past the
    server's limit ("too many clients") before Python frees them."""
    yield
    while _engines:
        _engines.pop().dispose()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_default_provider="ollama",
        llm_cache_enabled=False,
        llm_cache_dir=str(tmp_path / "cache"),
    )


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    url = os.environ.get(
        "TEST_DATABASE_URL", "postgresql+psycopg://bank:bank@localhost:5432/bank_test"
    )
    try:
        engine = create_engine(url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("Postgres not available (set TEST_DATABASE_URL)")
    os.environ["DATABASE_URL"] = url
    from alembic.config import Config

    from alembic import command

    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield url


WIPE = (
    "DELETE FROM reviewer_feedback; DELETE FROM proposed_actions; DELETE FROM tool_calls; "
    "DELETE FROM graph_checkpoints; DELETE FROM eval_case_results; DELETE FROM eval_runs; "
    "DELETE FROM agent_runs; DELETE FROM case_notes; DELETE FROM documents; DELETE FROM cases; "
    "DELETE FROM mock_crm_customers; DELETE FROM mock_core_accounts; DELETE FROM mock_registry_companies; DELETE FROM idempotency_keys; "
    "DELETE FROM mock_document_requests; DELETE FROM users"
)


@pytest.fixture
def api(database_url: str, monkeypatch: pytest.MonkeyPatch):
    """An app client plus signed-in headers for each role. Tool calls to the mock bank
    systems go to the same app in-process."""
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.core.security import hash_password
    from app.db.models import User
    from app.db.session import get_engine, get_sessionmaker

    monkeypatch.setenv("AGENT_MODE", "rules")
    monkeypatch.setenv("RAG_USE_VECTOR", "false")
    monkeypatch.setenv("DOCUMENT_METHOD", "rules")
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text(WIPE))
    from app.main import create_app

    app = create_app()
    import app.tools.executor as executor_mod
    from app.mock_systems.service import service_headers

    monkeypatch.setattr(
        executor_mod,
        "default_http",
        lambda: TestClient(app, base_url="http://testserver/mock", headers=service_headers()),
    )
    with get_sessionmaker()() as db:
        for email, role in [
            ("analyst@test.example", "analyst"),
            ("analyst2@test.example", "analyst"),
            ("compliance@test.example", "compliance"),
            ("admin@test.example", "admin"),
        ]:
            db.add(
                User(
                    email=email,
                    display_name=role,
                    role=role,
                    password_hash=hash_password("pw-123456"),
                )
            )
        db.commit()
    client = TestClient(app)

    def headers(role: str) -> dict[str, str]:
        email = {"analyst": "analyst@test.example", "analyst2": "analyst2@test.example"}.get(
            role, f"{role}@test.example"
        )
        token = client.post(
            "/api/v1/auth/login", json={"email": email, "password": "pw-123456"}
        ).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    client.headers_for = headers  # type: ignore[attr-defined]
    yield client
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
