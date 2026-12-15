from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from app.core.config import Settings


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
