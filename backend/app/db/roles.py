"""The app's own database account, with no more rights than it needs (SEC, TM-07).

    python -m app.db.roles           # as the superuser, after the migrations
    python -m app.db.roles --check   # as the app: prove what it cannot do

Compose runs the first form in the one-shot `migrate` service, the only container that can
reach Postgres as the superuser: through the shared Unix socket, so without any password. The
API and the worker sign in as ``bank_app``, which owns nothing: it reads and writes rows, and it
can only read and append to the audit log. With DB_ADMIN_LOCK=true the superuser loses its
password, so nobody can use it over the network.
"""

from __future__ import annotations

import os
import sys

import psycopg
from psycopg import errors, sql

from app.core.config import get_settings

APP_ROLE = "bank_app"


def connect() -> psycopg.Connection:
    url = get_settings().database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    return psycopg.connect(url)


def provision(conn: psycopg.Connection, password: str, *, lock_admin: bool) -> None:
    """Create or repair the app account. Safe to run again after every migration."""
    role = sql.Identifier(APP_ROLE)
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,)).fetchone():
        conn.execute(sql.SQL("CREATE ROLE {}").format(role))
    conn.execute(
        sql.SQL(
            "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS "
            "PASSWORD {}"
        ).format(role, sql.Literal(password))
    )
    for statement in (
        "GRANT USAGE ON SCHEMA public TO {}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}",
        # Append-only (SEC): the trigger blocks changes, and now the account has no right to
        # try them or to switch the trigger off.
        "REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM {}",
        "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {}",
        "GRANT analytics_reader TO {}",  # text-to-SQL steps down to this role
    ):
        conn.execute(sql.SQL(statement).format(role))
    if lock_admin:
        conn.execute("ALTER ROLE CURRENT_USER PASSWORD NULL")


def check(conn: psycopg.Connection) -> list[tuple[str, bool]]:
    """What the signed-in account must not be able to do. Changes nothing."""
    row = conn.execute(
        "SELECT rolsuper, rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication "
        "FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert row is not None
    results = [("is not a superuser", not row[0]), ("has no admin rights", not row[1])]
    for label, statement in (
        ("cannot change the audit log", "UPDATE audit_log SET event_type = event_type"),
        ("cannot delete from the audit log", "DELETE FROM audit_log"),
        ("cannot switch off the audit trigger", "ALTER TABLE audit_log DISABLE TRIGGER ALL"),
        ("cannot create tables", "CREATE TABLE public.should_fail (id int)"),
    ):
        refused = False
        try:
            with conn.transaction(force_rollback=True):
                conn.execute(statement)
        except errors.InsufficientPrivilege:
            refused = True
        except errors.RaiseException:  # only the trigger stopped it, not the account's rights
            pass
        results.append((label, refused))
    return results


def main() -> int:
    if "--check" in sys.argv:
        with connect() as conn:
            user = conn.execute("SELECT current_user").fetchone()
            print(f"signed in as {user[0] if user else '?'}")
            results = check(conn)
        for label, ok in results:
            print(f"{'ok  ' if ok else 'FAIL'}  {label}")
        return 0 if all(ok for _, ok in results) else 1

    lock = os.environ.get("DB_ADMIN_LOCK", "false") == "true"
    with connect() as conn:
        provision(conn, os.environ["DB_PASSWORD"], lock_admin=lock)
    print(f"{APP_ROLE} is ready; superuser sign-in over the network: {'off' if lock else 'on'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
