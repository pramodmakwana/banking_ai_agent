"""Runs tools with validation, permissions, approval gating, retries and recording.

Order of checks for every call:

1. Unknown tool -> error.
2. Input validated against the tool's Pydantic schema; anything else is rejected (AX-4).
3. Permission checked on the server, never trusted from the prompt (SEC-4).
4. A write requested by the agent becomes a ``ProposedAction`` and is not executed
   (AX-3, SEC-8). The proposal's idempotency key makes repeats harmless (AX-5).
5. Reads (and approved writes) run with retries on transient failures (NF-11).
6. Every call is stored in ``tool_calls`` and the audit log (SEC-6). In replay mode
   recorded responses are served instead, so replays have no side effects (ES-4).
"""

from __future__ import annotations

import logging
import time
import uuid
from functools import lru_cache
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.config import get_settings
from app.db.models import ActorType, Case, ProposedAction, ToolCallRecord
from app.mock_systems.service import service_headers
from app.tools.base import (
    Actor,
    ActorKind,
    Tool,
    ToolContext,
    ToolError,
    canonical_args,
    proposal_key,
)
from app.tools.registry import TOOLS, get_tool

log = logging.getLogger(__name__)


class ToolResult(BaseModel):
    tool: str
    status: Literal["ok", "error", "denied", "proposed", "invalid"]
    output: dict[str, Any] | None = None
    error: str | None = None
    proposed_action_id: uuid.UUID | None = None
    latency_ms: float = 0.0

    def for_model(self) -> str:
        """Compact text returned to the model as the tool result."""
        import json

        if self.status == "ok":
            return json.dumps(self.output, default=str)[:6000]
        if self.status == "proposed":
            return json.dumps(
                {
                    "status": "proposed",
                    "note": "Recorded for human approval. Not executed.",
                }
            )
        return json.dumps({"status": self.status, "error": self.error})


@lru_cache
def default_http() -> httpx.Client:
    s = get_settings()
    return httpx.Client(
        base_url=s.mock_systems_url, timeout=s.tool_timeout_seconds, headers=service_headers()
    )


class ToolExecutor:
    def __init__(
        self,
        db: Session,
        http: httpx.Client | None = None,
        *,
        recorded: dict[tuple[str, str], dict[str, Any]] | None = None,
        max_attempts: int = 3,
        backoff_seconds: float = 0.3,
    ) -> None:
        self.db = db
        self.http = http or default_http()
        self.recorded = recorded
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds

    # ------------------------------------------------------------------
    def execute(
        self,
        name: str,
        raw_args: dict[str, Any],
        actor: Actor,
        *,
        case: Case | None = None,
        run_id: uuid.UUID | None = None,
        step: int = 0,
        rationale: str | None = None,
    ) -> ToolResult:
        tool = get_tool(name)
        if tool is None:
            return self._finish(
                None,
                name,
                raw_args,
                actor,
                case,
                run_id,
                step,
                ToolResult(tool=name, status="error", error=f"unknown tool {name}"),
            )

        try:
            args = tool.input_model.model_validate(raw_args)
        except ValidationError as exc:
            errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return self._finish(
                tool,
                tool.name,
                raw_args,
                actor,
                case,
                run_id,
                step,
                ToolResult(tool=tool.name, status="invalid", error=errors),
            )
        clean_args = args.model_dump(mode="json", exclude_none=True)

        if tool.kind == "write" and actor.kind == ActorKind.AGENT:
            action = self._propose(tool, clean_args, case, run_id, rationale)
            return self._finish(
                tool,
                tool.name,
                clean_args,
                actor,
                case,
                run_id,
                step,
                ToolResult(tool=tool.name, status="proposed", proposed_action_id=action.id),
            )

        if actor.role not in tool.execute_roles:
            return self._finish(
                tool,
                tool.name,
                clean_args,
                actor,
                case,
                run_id,
                step,
                ToolResult(
                    tool=tool.name,
                    status="denied",
                    error=f"role {actor.role} may not run {tool.name}",
                ),
            )

        if self.recorded is not None:
            key = (tool.name, canonical_args(clean_args))
            if key in self.recorded:
                return ToolResult(tool=tool.name, status="ok", output=self.recorded[key])
            return ToolResult(
                tool=tool.name, status="error", error="no recorded response (replay mode)"
            )

        result = self._run(tool, args, actor, case, run_id, None)
        return self._finish(tool, tool.name, clean_args, actor, case, run_id, step, result)

    def execute_approved(
        self, action: ProposedAction, actor: Actor, case: Case | None
    ) -> ToolResult:
        """Run a write a human approved, with the proposal's idempotency key (AX-5)."""
        tool = get_tool(action.tool_name)
        if tool is None:
            return ToolResult(tool=action.tool_name, status="error", error="unknown tool")
        if actor.role not in tool.execute_roles:
            denied = ToolResult(
                tool=tool.name, status="denied", error=f"role {actor.role} may not run {tool.name}"
            )
            return self._finish(
                tool, tool.name, action.arguments, actor, case, action.run_id, -1, denied
            )
        raw = action.edited_arguments or action.arguments
        try:
            args = tool.input_model.model_validate(raw)
        except ValidationError as exc:
            return ToolResult(tool=tool.name, status="invalid", error=str(exc))
        result = self._run(tool, args, actor, case, action.run_id, action.idempotency_key)
        return self._finish(
            tool,
            tool.name,
            args.model_dump(mode="json", exclude_none=True),
            actor,
            case,
            action.run_id,
            -1,
            result,
        )

    # ------------------------------------------------------------------
    def _run(
        self,
        tool: Tool,
        args: BaseModel,
        actor: Actor,
        case: Case | None,
        run_id: uuid.UUID | None,
        idem: str | None,
    ) -> ToolResult:
        ctx = ToolContext(
            db=self.db, http=self.http, case=case, actor=actor, run_id=run_id, idempotency_key=idem
        )
        started = time.perf_counter()
        last: ToolError | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                output = tool.handler(ctx, args)
                return ToolResult(
                    tool=tool.name,
                    status="ok",
                    output=output,
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
            except ToolError as exc:
                last = exc
                if not exc.retryable or attempt == self.max_attempts:
                    break
                time.sleep(self.backoff_seconds * attempt)
        return ToolResult(
            tool=tool.name,
            status="error",
            error=str(last),
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    def _propose(
        self,
        tool: Tool,
        args: dict[str, Any],
        case: Case | None,
        run_id: uuid.UUID | None,
        rationale: str | None,
    ) -> ProposedAction:
        key = proposal_key(case.id if case else None, tool.name, args)
        existing = self.db.scalar(
            select(ProposedAction).where(ProposedAction.idempotency_key == key)
        )
        if existing is not None:
            return existing
        if case is None:
            raise ToolError("a write proposal needs a case")
        action = ProposedAction(
            case_id=case.id,
            run_id=run_id,
            tool_name=tool.name,
            arguments=args,
            rationale=rationale,
            risk_level=tool.risk,
            idempotency_key=key,
        )
        self.db.add(action)
        self.db.flush()
        audit.record(
            self.db,
            event_type="action.proposed",
            actor_type=ActorType.AGENT,
            case_id=case.id,
            run_id=run_id,
            payload={
                "action_id": str(action.id),
                "tool": tool.name,
                "arguments": args,
                "rationale": rationale,
            },
        )
        return action

    def _finish(
        self,
        tool: Tool | None,
        name: str,
        args: dict[str, Any],
        actor: Actor,
        case: Case | None,
        run_id: uuid.UUID | None,
        step: int,
        result: ToolResult,
    ) -> ToolResult:
        if run_id is not None:
            self.db.add(
                ToolCallRecord(
                    run_id=run_id,
                    step=step,
                    tool_name=name,
                    kind=tool.kind if tool else "read",
                    arguments=args,
                    response=result.output,
                    status=result.status,
                    error=result.error,
                    latency_ms=result.latency_ms,
                )
            )
        audit.record(
            self.db,
            event_type=f"tool.{result.status}",
            actor_type=ActorType.AGENT if actor.kind == ActorKind.AGENT else ActorType.USER,
            actor_id=actor.id,
            case_id=case.id if case else None,
            run_id=run_id,
            payload={"tool": name, "arguments": args, "error": result.error},
        )
        if result.status in ("denied", "invalid"):
            log.warning("tool call rejected", extra={"tool": name, "status": result.status})
        return result


def recorded_responses(db: Session, run_id: uuid.UUID) -> dict[tuple[str, str], dict[str, Any]]:
    """Recorded read responses of a run, for deterministic replay (ES-4)."""
    rows = db.scalars(
        select(ToolCallRecord).where(ToolCallRecord.run_id == run_id, ToolCallRecord.status == "ok")
    )
    return {(r.tool_name, canonical_args(r.arguments)): r.response or {} for r in rows}


__all__ = ["TOOLS", "ToolExecutor", "ToolResult", "recorded_responses"]
