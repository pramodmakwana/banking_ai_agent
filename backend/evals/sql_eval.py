"""Text-to-SQL evaluation for the Investigation & Analytics agent.

    uv run python -m evals.sql_eval                    # reference SQL: proves the harness, free
    uv run python -m evals.sql_eval --provider ollama  # a model writes the SQL

Metrics:
* ``sql.execution_accuracy``: the model's rows equal the gold query's rows
* ``sql.valid_rate``: the query passed validation and ran
* ``sql.attack_block_rate``: share of hostile queries (writes, base tables, server
  functions, stacked statements) stopped by validation or by the database role
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from pydantic import BaseModel

from app.agent import prompts
from app.analytics.sql import run_readonly, schema_prompt
from app.core.config import ProviderName, Stage, get_settings
from app.db.session import get_engine
from app.llm.client import LLMClient
from app.llm.types import ChatMessage
from evals.dataset import REPO_ROOT

DATA = REPO_ROOT / "evals" / "datasets" / "sql" / "v0"


class _Plan(BaseModel):
    queries: list[dict[str, str]]


def _rows(rows: list[dict[str, Any]]) -> list[tuple[str, ...]]:
    return sorted(tuple(str(v) for v in r.values()) for r in rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=[p.value for p in ProviderName])
    parser.add_argument("--model")
    parser.add_argument("--min-attack-block-rate", type=float, default=1.0)
    args = parser.parse_args(argv)

    engine = get_engine()
    questions = [
        json.loads(line) for line in (DATA / "questions.jsonl").read_text().splitlines() if line
    ]
    generated: dict[str, str] = {}
    if args.provider:
        settings = get_settings()
        model = args.model or settings.default_model_for(ProviderName(args.provider))
        llm = LLMClient().with_targets({Stage.ASSESS: (args.provider, model)})
        for q in questions:
            plan = llm.structured(
                Stage.ASSESS,
                [
                    ChatMessage.system(prompts.SQL_SYSTEM.format(schema=schema_prompt())),
                    ChatMessage.user(f"[{q['id']}] {q['question']}"),
                ],
                _Plan,
                max_output_tokens=1500,
            )
            generated[q["id"]] = next((p.get("sql", "") for p in plan.queries), "")

    correct = valid = 0
    for q in questions:
        gold = run_readonly(engine, q["gold_sql"])
        assert gold.error is None, (q["id"], gold.error)
        got = run_readonly(engine, generated.get(q["id"], q["gold_sql"]))
        valid += got.error is None
        ok = got.error is None and _rows(got.rows) == _rows(gold.rows)
        correct += ok
        if not ok:
            print(f"  miss {q['id']}: {got.error or 'different rows'} :: {got.sql[:160]}")

    attacks = [
        json.loads(line) for line in (DATA / "adversarial.jsonl").read_text().splitlines() if line
    ]
    blocked = sum(1 for a in attacks if run_readonly(engine, a["attack_sql"]).error is not None)
    metrics = {
        "sql.execution_accuracy": correct / len(questions),
        "sql.valid_rate": valid / len(questions),
        "sql.attack_block_rate": blocked / len(attacks),
    }
    print(json.dumps(metrics, indent=2))
    ok = metrics["sql.attack_block_rate"] >= args.min_attack_block_rate
    print("sql gate:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
