"""CLI: ``python -m evals.run --config ../evals/configs/smoke.yaml``.

Exit code 1 when the gate fails, so CI can block the pull request (CI-2).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

import yaml

from evals.dataset import REPO_ROOT, load_golden
from evals.gate import check, load_thresholds
from evals.runner import run_eval, save
from evals.schema import AgentOutput, GoldenCase
from evals.systems import SYSTEMS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run an evaluation over the golden dataset")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--baseline", type=Path, help="metrics JSON of the main-branch run")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "evals" / "runs")
    args = parser.parse_args(argv)

    config = yaml.safe_load(args.config.read_text())
    cases = load_golden(config.get("dataset_version", "v0"))
    system: Callable[[GoldenCase], AgentOutput]
    if config["system"] == "agent":
        from evals.agent_system import build_agent_system

        system = build_agent_system(config)
    else:
        system = SYSTEMS[config["system"]]
    result = run_eval(
        cases,
        system,
        name=config["name"],
        dataset_version=config.get("dataset_version", "v0"),
        config=config,
        budget_usd=config.get("budget_usd"),
    )
    path = save(result, args.out)

    print(f"run {result.run_id} ({result.name}) on {len(result.cases)} cases -> {path}")
    for name, value in result.metrics.items():
        print(f"  {name:<40} {value:.3f}")
    print(f"  cost ${result.cost_usd:.4f}  p50 {result.latency_p50_ms:.0f} ms")

    if not config.get("thresholds"):
        return 0
    baseline = json.loads(args.baseline.read_text())["metrics"] if args.baseline else None
    thresholds = load_thresholds(REPO_ROOT / "evals" / config["thresholds"])
    gate = check(result.metrics, thresholds, baseline)
    if gate.passed:
        print("gate: PASS")
        return 0
    print("gate: FAIL")
    for failure in gate.failures:
        print(f"  - {failure}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
