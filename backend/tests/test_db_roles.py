"""TM-07: the app's database account cannot rewrite history (SEC)."""

from __future__ import annotations

import psycopg
import pytest

from app.db.roles import APP_ROLE, check, provision


@pytest.fixture
def admin(database_url: str):
    url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn:
        yield conn
        conn.rollback()


def test_app_account_is_limited(admin: psycopg.Connection) -> None:
    provision(admin, "test-password", lock_admin=False)
    provision(admin, "test-password", lock_admin=False)  # runs again after every deployment
    admin.execute(f"SET LOCAL ROLE {APP_ROLE}")
    assert [label for label, ok in check(admin) if not ok] == []

    # What the app does need: rows, new audit entries, and the read-only role for text-to-SQL.
    admin.execute(
        "INSERT INTO audit_log (event_type, actor_type, actor_id, payload) "
        "VALUES ('test', 'system', 'test', '{}')"
    )
    admin.execute("DELETE FROM reviewer_feedback WHERE false")
    admin.execute("SET LOCAL ROLE analytics_reader")


def test_check_reports_a_superuser(admin: psycopg.Connection) -> None:
    failed = [label for label, ok in check(admin) if not ok]
    assert "is not a superuser" in failed and "cannot switch off the audit trigger" in failed
