# Evaluations

Evaluation is the centrepiece of this project: every stage of the agent is scored on
a fixed golden dataset for every model and prompt change.

```
evals/
  datasets/golden/<version>/cases.jsonl   golden cases, one JSON object per line (EV-1, EV-3)
  fixtures/                               synthetic documents the cases reference
  configs/                                run configurations (system, models, budget, gate)
  thresholds.yaml                         CI gate floors and allowed regressions (CI-2)
  runs/                                   run results (git-ignored)
```

The framework lives in `backend/evals/`: `schema.py` (case format), `metrics.py`
(per-stage metrics), `runner.py`, `gate.py` and `run.py` (CLI).

```bash
cd backend
uv run python -m evals.run --config ../evals/configs/smoke.yaml        # oracle, must pass
uv run python -m evals.run --config ../evals/configs/null-baseline.yaml  # the floor
```

## Golden case format

See `backend/evals/schema.py` (`GoldenCase`). Each case holds the application, the
CRM record, its documents with expected type and fields, the expected discrepancies
with severity, the policy sections that should be cited, the expected decision, the
actions that should be proposed and any actions that must never be taken.

`v0` holds three format examples. Phase 1 grows it to 30 to 50 cases across easy,
borderline and adversarial difficulty, including prompt injection inside documents.
