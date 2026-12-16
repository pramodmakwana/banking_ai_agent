"""Store eval runs in Postgres so the Evaluation Studio can browse and compare them (ES-1)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AgentRun, EvalCaseResult, EvalRun
from evals.runner import RunResult


def create_run(db: Session, name: str, dataset_version: str, config: dict[str, Any]) -> EvalRun:
    run = EvalRun(name=name, dataset_version=dataset_version, config=config, status="running")
    db.add(run)
    db.flush()
    return run


def store_result(db: Session, result: RunResult, run: EvalRun | None = None) -> EvalRun:
    if run is None:
        run = create_run(db, result.name, result.dataset_version, result.config)
    run.git_commit = result.git_commit
    run.metrics = result.metrics
    run.cost_usd = result.cost_usd
    run.latency_p50_ms = result.latency_p50_ms
    run.latency_p95_ms = result.latency_p95_ms
    run.started_at = result.started_at
    run.finished_at = result.finished_at
    run.status = "stopped" if result.stopped_early else "completed"
    run.error = result.stopped_early
    for c in result.cases:
        agent_run_id = None
        raw = (c.output.get("meta") or {}).get("run_id")
        if raw:
            try:
                candidate = uuid.UUID(raw)
                agent_run_id = candidate if db.get(AgentRun, candidate) else None
            except ValueError:
                agent_run_id = None
        db.add(
            EvalCaseResult(
                eval_run_id=run.id,
                case_key=c.case_key,
                agent_run_id=agent_run_id,
                passed=c.passed,
                scores=c.scores,
                failures=[{"rule": f} for f in c.failures],
                cost_usd=c.cost_usd,
                latency_ms=c.latency_ms,
                difficulty=c.difficulty,
                error=c.error,
                output=c.output,
            )
        )
    db.flush()
    return run
