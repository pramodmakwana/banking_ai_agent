"""Evaluation Studio API: start a run, see per-agent metrics, compare, inspect failures."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.db


def _wait(api: TestClient, h: dict[str, str], run_id: str) -> dict:
    for _ in range(600):
        run = api.get(f"/api/v1/evals/runs/{run_id}", headers=h).json()
        if run["status"] != "running":
            return run
        time.sleep(0.2)
    raise AssertionError("eval run did not finish")


def test_studio_runs_compare_and_failures(api: TestClient) -> None:
    h = api.headers_for("analyst")  # type: ignore[attr-defined]
    keys = {c["key"] for c in api.get("/api/v1/evals/configs", headers=h).json()}
    assert {"ci-rules", "smoke", "null-baseline", "ollama"} <= keys
    assert api.post("/api/v1/evals/runs", json={"config": "openai"}, headers=h).status_code == 403

    oracle = _wait(
        api, h, api.post("/api/v1/evals/runs", json={"config": "smoke"}, headers=h).json()["id"]
    )
    null = _wait(
        api,
        h,
        api.post("/api/v1/evals/runs", json={"config": "null-baseline"}, headers=h).json()["id"],
    )
    assert oracle["status"] == "completed" and oracle["metrics"]["cases.pass_rate"] == 1.0
    assert "document_intelligence" in oracle["by_agent"]

    cmp = api.get(
        f"/api/v1/evals/compare?base={oracle['id']}&candidate={null['id']}", headers=h
    ).json()
    assert cmp["gate"]["passed"] is False
    assert cmp["flips"] and all(
        f["base_passed"] and not f["candidate_passed"] for f in cmp["flips"]
    )
    assert any(
        m["metric"] == "decision.accuracy" and m["improved"] is False for m in cmp["metrics"]
    )

    failed = api.get(f"/api/v1/evals/runs/{null['id']}/cases?failed_only=true", headers=h).json()
    assert failed and failed[0]["blamed_agent"] is not None
    detail = api.get(
        f"/api/v1/evals/runs/{null['id']}/cases/{failed[0]['case_key']}", headers=h
    ).json()
    assert detail["expected"]["expected_decision"] and "decision" in detail["output"]

    agents = api.get("/api/v1/agents", headers=h).json()
    assert [a["key"] for a in agents["agents"]][:2] == ["supervisor", "document_intelligence"]
