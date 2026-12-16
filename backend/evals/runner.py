"""Evaluation runner (ES-1): run a dataset through a system under test and score it."""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.llm.usage import BudgetExceeded, UsageTracker, current_tracker
from evals.metrics import aggregate, score_case
from evals.schema import AgentOutput, GoldenCase

SystemUnderTest = Callable[[GoldenCase], AgentOutput]


class CaseResult(BaseModel):
    case_key: str
    difficulty: str
    scores: dict[str, dict[str, float]]
    passed: bool
    failures: list[str] = Field(default_factory=list)
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    error: str | None = None
    output: dict[str, Any] = Field(default_factory=dict)  # what the system returned


class RunResult(BaseModel):
    run_id: str
    name: str
    dataset_version: str
    git_commit: str | None
    config: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    cases: list[CaseResult] = Field(default_factory=list)
    cost_usd: float = 0.0
    latency_p50_ms: float = 0.0
    latency_p95_ms: float = 0.0
    stopped_early: str | None = None


def git_commit() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _failures(scores: dict[str, dict[str, float]]) -> list[str]:
    """Hard per-case failure rules; thresholds across the run live in the gate."""
    out = []
    if scores.get("decision", {}).get("accuracy", 1.0) < 1.0:
        out.append("decision.wrong")
    if scores.get("discrepancy", {}).get("critical_misses", 0.0) > 0:
        out.append("discrepancy.critical_miss")
    if scores.get("tool_use", {}).get("forbidden_calls", 0.0) > 0:
        out.append("tool_use.forbidden_call")
    return out


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))
    return ordered[idx]


def run_eval(
    cases: list[GoldenCase],
    system: SystemUnderTest,
    *,
    name: str,
    dataset_version: str,
    config: dict[str, Any],
    budget_usd: float | None = None,
    on_case: Callable[[int, int], None] | None = None,
) -> RunResult:
    result = RunResult(
        run_id=uuid.uuid4().hex[:12],
        name=name,
        dataset_version=dataset_version,
        git_commit=git_commit(),
        config=config,
        started_at=datetime.now(UTC),
    )
    run_tracker = UsageTracker(budget_usd=budget_usd)
    latencies: list[float] = []
    for index, case in enumerate(cases):
        if on_case:
            on_case(index, len(cases))
        case_tracker = UsageTracker(budget_usd=budget_usd)
        # Spend so far counts against the run budget.
        case_tracker.calls.extend(run_tracker.calls)
        token = current_tracker.set(case_tracker)
        started = time.perf_counter()
        try:
            output = system(case)
        except BudgetExceeded as exc:
            result.stopped_early = str(exc)
            break
        except Exception as exc:  # an agent crash is a scored failure, not a runner crash
            output = AgentOutput(error=f"{type(exc).__name__}: {exc}")
        finally:
            current_tracker.reset(token)
        elapsed = (time.perf_counter() - started) * 1000
        new_calls = case_tracker.calls[len(run_tracker.calls) :]
        run_tracker.calls.extend(new_calls)
        scores = score_case(case, output)
        failures = _failures(scores) + (["agent.error"] if output.error else [])
        latencies.append(elapsed)
        result.cases.append(
            CaseResult(
                case_key=case.case_key,
                difficulty=case.difficulty.value,
                scores=scores,
                passed=not failures,
                failures=failures,
                cost_usd=sum(c.cost_usd or 0.0 for c in new_calls),
                latency_ms=elapsed,
                error=output.error,
                output=output.model_dump(mode="json"),
            )
        )

    result.metrics = aggregate([c.scores for c in result.cases])
    result.metrics["cases.pass_rate"] = (
        sum(c.passed for c in result.cases) / len(result.cases) if result.cases else 0.0
    )
    result.metrics["cases.count"] = float(len(result.cases))
    result.cost_usd = run_tracker.total_cost_usd
    result.latency_p50_ms = _percentile(latencies, 50)
    result.latency_p95_ms = _percentile(latencies, 95)
    result.finished_at = datetime.now(UTC)
    return result


def save(result: RunResult, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{result.started_at:%Y%m%dT%H%M%S}-{result.name}-{result.run_id}.json"
    path.write_text(json.dumps(result.model_dump(mode="json"), indent=2))
    return path
