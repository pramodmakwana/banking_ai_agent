from __future__ import annotations

import json
from pathlib import Path

from evals.schema import GoldenCase

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASETS = REPO_ROOT / "evals" / "datasets"


def load_golden(version: str = "v0", name: str = "golden") -> list[GoldenCase]:
    path = DATASETS / name / version / "cases.jsonl"
    cases = []
    for lineno, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            cases.append(GoldenCase.model_validate(json.loads(line)))
        except Exception as exc:  # pragma: no cover - surfaced as a clear message
            raise ValueError(f"{path}:{lineno}: invalid golden case: {exc}") from exc
    keys = [c.case_key for c in cases]
    if len(keys) != len(set(keys)):
        raise ValueError(f"{path}: duplicate case_key")
    return cases
