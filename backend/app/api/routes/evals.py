"""Evaluation Studio API (ES-1..ES-5): runs, per-agent metrics, comparison, failures."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import CurrentUser
from app.audit import service as audit
from app.core.config import get_settings
from app.db.models import ActorType, EvalCaseResult, EvalRun, ReviewerFeedback
from app.db.session import DbSession, get_sessionmaker

router = APIRouter(prefix="/api/v1/evals", tags=["evaluation studio"])
log = logging.getLogger(__name__)

# Lower is better for these; everything else is higher-is-better.
LOWER_IS_BETTER = {
    "discrepancy.critical_misses",
    "tool_use.forbidden_calls",
    "critic.intervention_rate",
    "critic.blocking_issues",
    "decision.escalated",
}
PIPELINE = [
    ("classification", "document_intelligence"),
    ("extraction", "document_intelligence"),
    ("discrepancy", "investigation"),
    ("analytics", "investigation"),
    ("retrieval", "policy_rag"),
    ("decision", "investigation"),
    ("tool_use", "action"),
]


def _repo_root() -> Path:
    from evals.dataset import REPO_ROOT

    return REPO_ROOT


def _configs() -> dict[str, dict[str, Any]]:
    out = {}
    for path in sorted((_repo_root() / "evals" / "configs").glob("*.yaml")):
        cfg = yaml.safe_load(path.read_text())
        out[path.stem] = cfg
    return out


class ConfigOut(BaseModel):
    key: str
    name: str
    system: str
    dataset_version: str
    budget_usd: float | None
    description: str


class RunOut(BaseModel):
    id: uuid.UUID
    name: str
    dataset_version: str
    git_commit: str | None
    status: str
    config: dict[str, Any]
    metrics: dict[str, float]
    by_agent: dict[str, dict[str, float]]
    cost_usd: float
    latency_p50_ms: float
    latency_p95_ms: float
    progress: dict[str, Any]
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class CaseOut(BaseModel):
    id: uuid.UUID
    case_key: str
    difficulty: str | None
    passed: bool
    failures: list[str]
    blamed_agent: str | None
    scores: dict[str, dict[str, float]]
    agent_run_id: uuid.UUID | None
    cost_usd: float
    latency_ms: float
    error: str | None


class CaseDetail(CaseOut):
    expected: dict[str, Any]
    output: dict[str, Any]


class StartIn(BaseModel):
    config: str


def by_agent(metrics: dict[str, float]) -> dict[str, dict[str, float]]:
    from evals.metrics import AGENT_OF_STAGE

    grouped: dict[str, dict[str, float]] = {}
    for key, value in metrics.items():
        stage = key.split(".")[0]
        agent = AGENT_OF_STAGE.get(stage, "overall")
        grouped.setdefault(agent, {})[key] = value
    return grouped


def blame(scores: dict[str, dict[str, float]], output: dict[str, Any]) -> str | None:
    """The first agent in the pipeline whose metric fell short: where to start debugging."""
    for stage, agent in PIPELINE:
        s = scores.get(stage)
        if not s:
            continue
        if any(
            v < 1.0
            for k, v in s.items()
            if k not in ("critical_misses", "forbidden_calls", "escalated", "mrr", "exact_match")
        ):
            return agent
        if s.get("critical_misses", 0) > 0 or s.get("forbidden_calls", 0) > 0:
            return agent
    if output.get("error"):
        return "supervisor"
    return None


def run_out(r: EvalRun) -> RunOut:
    return RunOut(
        id=r.id,
        name=r.name,
        dataset_version=r.dataset_version,
        git_commit=r.git_commit,
        status=r.status,
        config=r.config,
        metrics=r.metrics or {},
        by_agent=by_agent(r.metrics or {}),
        cost_usd=r.cost_usd,
        latency_p50_ms=r.latency_p50_ms,
        latency_p95_ms=r.latency_p95_ms,
        progress=r.progress or {},
        error=r.error,
        started_at=r.started_at,
        finished_at=r.finished_at,
    )


def case_out(c: EvalCaseResult) -> CaseOut:
    return CaseOut(
        id=c.id,
        case_key=c.case_key,
        difficulty=c.difficulty,
        passed=c.passed,
        failures=[f.get("rule", "") for f in c.failures],
        blamed_agent=None if c.passed else blame(c.scores, c.output or {}),
        scores=c.scores,
        agent_run_id=c.agent_run_id,
        cost_usd=c.cost_usd,
        latency_ms=c.latency_ms,
        error=c.error,
    )


@router.get("/configs", response_model=list[ConfigOut])
def configs(user: CurrentUser) -> list[ConfigOut]:
    out = []
    for key, cfg in _configs().items():
        path = _repo_root() / "evals" / "configs" / f"{key}.yaml"
        first = next(
            (line[1:].strip() for line in path.read_text().splitlines() if line.startswith("#")), ""
        )
        out.append(
            ConfigOut(
                key=key,
                name=cfg.get("name", key),
                system=cfg.get("system", ""),
                dataset_version=cfg.get("dataset_version", "v0"),
                budget_usd=cfg.get("budget_usd"),
                description=first,
            )
        )
    return out


@router.get("/runs", response_model=list[RunOut])
def list_runs(db: DbSession, user: CurrentUser, limit: int = 50) -> list[RunOut]:
    rows = db.scalars(select(EvalRun).order_by(EvalRun.started_at.desc()).limit(limit))
    return [run_out(r) for r in rows]


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: uuid.UUID, db: DbSession, user: CurrentUser) -> RunOut:
    r = db.get(EvalRun, run_id)
    if r is None:
        raise HTTPException(404, "eval run not found")
    return run_out(r)


@router.get("/runs/{run_id}/cases", response_model=list[CaseOut])
def run_cases(
    run_id: uuid.UUID, db: DbSession, user: CurrentUser, failed_only: bool = False
) -> list[CaseOut]:
    stmt = select(EvalCaseResult).where(EvalCaseResult.eval_run_id == run_id)
    if failed_only:
        stmt = stmt.where(EvalCaseResult.passed.is_(False))
    return [case_out(c) for c in db.scalars(stmt.order_by(EvalCaseResult.case_key))]


@router.get("/runs/{run_id}/cases/{case_key}", response_model=CaseDetail)
def case_detail(run_id: uuid.UUID, case_key: str, db: DbSession, user: CurrentUser) -> CaseDetail:
    from evals.dataset import load_golden

    c = db.scalar(
        select(EvalCaseResult).where(
            EvalCaseResult.eval_run_id == run_id, EvalCaseResult.case_key == case_key
        )
    )
    run = db.get(EvalRun, run_id)
    if c is None or run is None:
        raise HTTPException(404, "case result not found")
    golden = next((g for g in load_golden(run.dataset_version) if g.case_key == case_key), None)
    expected = golden.model_dump(mode="json", exclude={"documents"}) if golden else {}
    return CaseDetail(**case_out(c).model_dump(), expected=expected, output=c.output or {})


@router.get("/compare")
def compare(
    base: uuid.UUID, candidate: uuid.UUID, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    """Side by side: metric deltas, per-agent view, cases that flipped, cost and latency (ES-2)."""
    from evals.gate import check, load_thresholds

    a, b = db.get(EvalRun, base), db.get(EvalRun, candidate)
    if a is None or b is None:
        raise HTTPException(404, "eval run not found")
    keys = sorted(set(a.metrics) | set(b.metrics))
    metrics = []
    for k in keys:
        va, vb = a.metrics.get(k), b.metrics.get(k)
        delta = None if va is None or vb is None else vb - va
        better = None
        if delta is not None and abs(delta) > 1e-9:
            better = (delta < 0) if k in LOWER_IS_BETTER else (delta > 0)
        metrics.append(
            {"metric": k, "base": va, "candidate": vb, "delta": delta, "improved": better}
        )
    ca = {
        c.case_key: c
        for c in db.scalars(select(EvalCaseResult).where(EvalCaseResult.eval_run_id == a.id))
    }
    cb = {
        c.case_key: c
        for c in db.scalars(select(EvalCaseResult).where(EvalCaseResult.eval_run_id == b.id))
    }
    flips = []
    for key in sorted(set(ca) & set(cb)):
        if ca[key].passed != cb[key].passed:
            flips.append(
                {
                    "case_key": key,
                    "base_passed": ca[key].passed,
                    "candidate_passed": cb[key].passed,
                    "blamed_agent": None
                    if cb[key].passed
                    else blame(cb[key].scores, cb[key].output or {}),
                }
            )
    gate = check(b.metrics, load_thresholds(_repo_root() / "evals" / "thresholds.yaml"), a.metrics)
    return {
        "base": run_out(a).model_dump(mode="json"),
        "candidate": run_out(b).model_dump(mode="json"),
        "metrics": metrics,
        "flips": flips,
        "gate": {"passed": gate.passed, "failures": gate.failures},
        "cost_delta_usd": b.cost_usd - a.cost_usd,
        "latency_p50_delta_ms": b.latency_p50_ms - a.latency_p50_ms,
    }


def execute_eval(eval_run_id: uuid.UUID, cfg: dict[str, Any]) -> None:
    """Run a stored eval: in a background thread (inline mode) or the Celery worker."""
    from evals.dataset import load_golden
    from evals.runner import run_eval
    from evals.store import store_result
    from evals.systems import SYSTEMS

    sessions = get_sessionmaker()
    try:
        system: Callable[[Any], Any]
        if cfg["system"] == "agent":
            from evals.agent_system import build_agent_system

            system = build_agent_system(cfg)
        else:
            system = SYSTEMS[cfg["system"]]
        cases = load_golden(cfg.get("dataset_version", "v0"))

        def progress(i: int, n: int) -> None:
            with sessions() as db:
                r = db.get(EvalRun, eval_run_id)
                if r is not None:
                    r.progress = {"done": i, "total": n}
                    db.commit()

        result = run_eval(
            cases,
            system,
            name=cfg["name"],
            dataset_version=cfg.get("dataset_version", "v0"),
            config=cfg,
            budget_usd=cfg.get("budget_usd"),
            on_case=progress,
        )
        with sessions() as db:
            run = db.get(EvalRun, eval_run_id)
            assert run is not None
            store_result(db, result, run)
            run.progress = {"done": len(result.cases), "total": len(cases)}
            db.commit()
    except Exception as exc:
        log.exception("eval run failed")
        with sessions() as db:
            run = db.get(EvalRun, eval_run_id)
            if run is not None:
                run.status = "failed"
                run.error = f"{type(exc).__name__}: {exc}"[:2000]
                db.commit()


@router.post("/runs", response_model=RunOut, status_code=202)
def start_run(body: StartIn, db: DbSession, user: CurrentUser) -> RunOut:
    cfg = _configs().get(body.config)
    if cfg is None:
        raise HTTPException(404, "unknown config")
    if (cfg.get("budget_usd") or 0) > 0 and user.role != "admin":
        raise HTTPException(403, "runs that can spend money need an admin")
    run = EvalRun(
        name=cfg["name"],
        dataset_version=cfg.get("dataset_version", "v0"),
        config=cfg,
        status="running",
        progress={"done": 0, "total": None},
    )
    db.add(run)
    db.flush()
    audit.record(
        db,
        event_type="eval.started",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        payload={"eval_run_id": str(run.id), "config": body.config},
    )
    db.commit()
    if get_settings().worker_mode == "celery":
        from app.worker import run_eval as run_eval_task

        run_eval_task.delay(str(run.id), cfg)
    else:
        threading.Thread(target=execute_eval, args=(run.id, cfg), daemon=True).start()
    return run_out(run)


@router.get("/golden-candidates")
def golden_candidates(db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    """Reviewer corrections that could become golden cases (HR-4, EV-4)."""
    rows = db.scalars(
        select(ReviewerFeedback).order_by(ReviewerFeedback.created_at.desc()).limit(200)
    )
    return [
        {
            "id": str(f.id),
            "case_id": str(f.case_id),
            "target": f.target,
            "path": f.path,
            "original_value": f.original_value,
            "corrected_value": f.corrected_value,
            "comment": f.comment,
            "promoted": f.promoted_to_golden,
        }
        for f in rows
    ]


@router.post("/golden-candidates/{feedback_id}/promote")
def promote(feedback_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    f = db.get(ReviewerFeedback, feedback_id)
    if f is None:
        raise HTTPException(404, "feedback not found")
    f.promoted_to_golden = True
    audit.record(
        db,
        event_type="feedback.promoted",
        actor_type=ActorType.USER,
        actor_id=str(user.id),
        case_id=f.case_id,
        payload={"feedback_id": str(f.id)},
    )
    db.commit()
    return {"id": str(f.id), "promoted": True}
