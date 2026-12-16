"""Safe text-to-SQL for the Investigation & Analytics agent.

Three layers, so one mistake cannot become a data leak or a write:

1. Validation (here): one statement, SELECT only, only allow-listed views, no
   dangerous functions, a row limit always applied.
2. Database role: queries run as ``analytics_reader``, which can read only the
   analytics views (identifiers in them are hashed) and nothing else.
3. Transaction: READ ONLY, with a statement timeout, always rolled back.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlglot import exp

ALLOWED_VIEWS: dict[str, str] = {
    "analytics_cases": "case_id uuid, reference text, case_type text, status text, risk_rating text, customer_ref text, created_at timestamptz",
    "analytics_documents": "document_id uuid, case_id uuid, customer_ref text, doc_type text, document_number_hash text, created_at timestamptz",
    "analytics_customers": "customer_id text, kyc_status text, address_hash text",
    "analytics_actions": "case_id uuid, tool_name text, status text, created_at timestamptz",
}
MAX_ROWS = 100
DENIED_FUNCTIONS = {
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "lo_import",
    "lo_export",
    "dblink",
    "set_config",
    "current_setting",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "query_to_xml",
    "copy",
    "txid_current",
}


class UnsafeQuery(ValueError):
    pass


def schema_prompt() -> str:
    return "\n".join(f"- {name}({cols})" for name, cols in ALLOWED_VIEWS.items())


def fingerprint(value: str | None) -> str | None:
    """Same hash the views use: md5(lower(btrim(x)))."""
    if value is None:
        return None
    return hashlib.md5(value.strip().lower().encode()).hexdigest()


def validate(sql: str) -> str:
    """Return a safe, limited query or raise UnsafeQuery."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as exc:
        raise UnsafeQuery(f"could not parse SQL: {str(exc).splitlines()[0]}") from exc
    if len(statements) != 1:
        raise UnsafeQuery("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Select | exp.Union | exp.Intersect | exp.Except):
        raise UnsafeQuery(f"only SELECT is allowed, got {type(tree).__name__}")
    forbidden = (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Drop,
        exp.Create,
        exp.Alter,
        exp.Command,
        exp.Into,
        exp.Merge,
    )
    for node in tree.walk():
        if isinstance(node, forbidden):
            raise UnsafeQuery(f"{type(node).__name__} is not allowed")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        if name in ctes:
            continue
        if table.args.get("db") or name not in ALLOWED_VIEWS:
            raise UnsafeQuery(f"table {table.sql()} is not in the allow-list")
    for fn in tree.find_all(exp.Func):
        fname = (fn.sql_name() if not isinstance(fn, exp.Anonymous) else fn.name).lower()
        if fname in DENIED_FUNCTIONS:
            raise UnsafeQuery(f"function {fname} is not allowed")
    limited = tree
    if isinstance(tree, exp.Select):
        limit = tree.args.get("limit")
        current = None
        if limit is not None:
            try:
                current = int(limit.expression.this)
            except (AttributeError, TypeError, ValueError):
                current = None
        if current is None or current > MAX_ROWS:
            limited = tree.limit(MAX_ROWS)
    else:
        limited = exp.select("*").from_(tree.subquery("q")).limit(MAX_ROWS)
    return limited.sql(dialect="postgres")


@dataclass
class QueryResult:
    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    latency_ms: float = 0.0


def run_readonly(
    engine: Engine, sql: str, params: dict[str, Any] | None = None, timeout_ms: int = 3000
) -> QueryResult:
    try:
        safe = validate(sql)
    except UnsafeQuery as exc:
        return QueryResult(sql=sql, error=f"rejected: {exc}")
    started = time.perf_counter()
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
            conn.execute(text("SET LOCAL ROLE analytics_reader"))
            result = conn.execute(text(safe), params or {})
            columns = list(result.keys())
            rows = [
                {
                    k: (str(v) if not isinstance(v, int | float | str | bool | type(None)) else v)
                    for k, v in zip(columns, r, strict=True)
                }
                for r in result.fetchall()
            ]
            return QueryResult(
                sql=safe,
                columns=columns,
                rows=rows,
                latency_ms=(time.perf_counter() - started) * 1000,
            )
        except Exception as exc:  # database refused it: report, never retry blindly
            return QueryResult(sql=safe, error=f"database error: {str(exc).splitlines()[0][:300]}")
        finally:
            tx.rollback()
