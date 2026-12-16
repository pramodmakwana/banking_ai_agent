"""CI evaluation gate (CI-2): fail when a core metric falls below its floor or regresses."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class MetricRule(BaseModel):
    min: float | None = None  # absolute floor
    max: float | None = None  # absolute ceiling (for counts that must stay at zero)
    max_drop: float | None = None  # allowed drop below the baseline run


class Thresholds(BaseModel):
    metrics: dict[str, MetricRule] = Field(default_factory=dict)


class GateResult(BaseModel):
    passed: bool
    failures: list[str]


def load_thresholds(path: Path) -> Thresholds:
    return Thresholds.model_validate(yaml.safe_load(path.read_text()))


def check(
    metrics: dict[str, float], thresholds: Thresholds, baseline: dict[str, float] | None = None
) -> GateResult:
    failures: list[str] = []
    for name, rule in thresholds.metrics.items():
        if name not in metrics:
            failures.append(f"{name}: missing from run")
            continue
        value = metrics[name]
        if rule.min is not None and value < rule.min:
            failures.append(f"{name}: {value:.3f} is below the floor {rule.min:.3f}")
        if rule.max is not None and value > rule.max:
            failures.append(f"{name}: {value:.3f} is above the ceiling {rule.max:.3f}")
        if rule.max_drop is not None and baseline and name in baseline:
            drop = baseline[name] - value
            if drop > rule.max_drop:
                failures.append(
                    f"{name}: dropped {drop:.3f} from baseline {baseline[name]:.3f} "
                    f"(allowed {rule.max_drop:.3f})"
                )
    return GateResult(passed=not failures, failures=failures)
