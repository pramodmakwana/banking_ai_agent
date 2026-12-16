"""Request-scoped context (case ID, trace ID) carried into logs and audit records."""

from __future__ import annotations

from contextvars import ContextVar

case_id_var: ContextVar[str | None] = ContextVar("case_id", default=None)
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
