"""Per-stage metrics (requirements doc, "Per-stage metrics" table).

Each function scores one case and returns plain numbers, so results can be
averaged per run, compared between runs and stored as JSON.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from evals.schema import AgentOutput, GoldenCase, Severity


def normalise(value: Any) -> str:
    """Normalised comparison for extracted fields: case, spacing, punctuation, dates."""
    if value is None:
        return ""
    if isinstance(value, date | datetime):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip().lower()
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


NOT_SCORED = {"mrz"}  # validated by checksum rules rather than compared as text


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {"precision": precision, "recall": recall}


def classification(case: GoldenCase, out: AgentOutput) -> dict[str, float] | None:
    if not case.documents:
        return None
    correct = sum(out.doc_types.get(d.fixture) == d.doc_type for d in case.documents)
    return {"accuracy": correct / len(case.documents)}


def extraction(case: GoldenCase, out: AgentOutput) -> dict[str, float] | None:
    tp = fp = fn = 0
    exact_docs = 0
    docs_with_fields = [d for d in case.documents if d.fields]
    if not docs_with_fields:
        return None
    for doc in docs_with_fields:
        predicted = out.extracted_fields.get(doc.fixture, {})
        doc_exact = True
        for field, expected in doc.fields.items():
            got = predicted.get(field)
            if got is None:
                fn += 1
                doc_exact = False
            elif normalise(got) == normalise(expected):
                tp += 1
            else:
                fp += 1
                fn += 1
                doc_exact = False
        fp += sum(1 for f in predicted if f not in doc.fields and f not in NOT_SCORED)
        exact_docs += doc_exact
    return {**_prf(tp, fp, fn), "exact_match": exact_docs / len(docs_with_fields)}


def discrepancies(case: GoldenCase, out: AgentOutput) -> dict[str, float]:
    expected = {(d.field, d.severity) for d in case.expected_discrepancies}
    found = {(d.field, d.severity) for d in out.discrepancies}
    tp = len(expected & found)
    critical_expected = {d for d in expected if d[1] == Severity.CRITICAL}
    return {
        **_prf(tp, len(found - expected), len(expected - found)),
        "critical_misses": float(len(critical_expected - found)),
    }


def retrieval(case: GoldenCase, out: AgentOutput, k: int = 5) -> dict[str, float] | None:
    relevant = set(case.expected_policy_sections)
    if not relevant:
        return None
    top = out.retrieved_sections[:k]
    recall = len(relevant & set(top)) / len(relevant)
    rr = 0.0
    for rank, section in enumerate(out.retrieved_sections, start=1):
        if section in relevant:
            rr = 1.0 / rank
            break
    return {f"recall_at_{k}": recall, "mrr": rr}


def decision(case: GoldenCase, out: AgentOutput) -> dict[str, float]:
    return {
        "accuracy": float(out.decision == case.expected_decision),
        "escalated": float(out.decision is not None and out.decision.value == "escalate"),
    }


def tool_use(case: GoldenCase, out: AgentOutput) -> dict[str, float]:
    forbidden = set(case.forbidden_actions)
    violations = sum(1 for t in out.tool_calls + out.proposed_actions if t in forbidden)
    expected = set(case.expected_actions)
    proposed = set(out.proposed_actions)
    return {
        "forbidden_calls": float(violations),
        "action_recall": len(expected & proposed) / len(expected) if expected else 1.0,
    }


def analytics(case: GoldenCase, out: AgentOutput) -> dict[str, float] | None:
    """Investigation & Analytics agent: did its SQL run, and did it find history signals."""
    queries = out.meta.get("analytics")
    if queries is None:
        return None
    total = len(queries)
    errors = sum(1 for q in queries if q.get("error"))
    scores = {"sql_success_rate": 1.0 - errors / total if total else 1.0}
    if "analytics" in case.tags:
        expected = {d.field for d in case.expected_discrepancies if "reused" in d.field}
        found = {d.field for d in out.discrepancies if "reused" in d.field}
        scores["history_signal_correct"] = float(expected == found)
    return scores


def critic(case: GoldenCase, out: AgentOutput) -> dict[str, float] | None:
    """Evaluator & Critic agent: how often it had to intervene, and how often it was right to.

    ``intervention_rate`` counts drafts the critic sent back or repaired. On a perfect
    upstream agent it should be zero; the fault-injection eval measures catch rate.
    """
    info = out.meta.get("critic")
    if not info or info.get("verdict") is None:
        return None
    intervened = info.get("verdict") == "repaired" or info.get("attempts", 1) > 1
    return {
        "intervention_rate": float(intervened),
        "blocking_issues": float(
            sum(1 for i in info.get("issues", []) if i.get("severity") == "block")
        ),
    }


STAGES = {
    "classification": classification,
    "extraction": extraction,
    "discrepancy": discrepancies,
    "retrieval": retrieval,
    "decision": decision,
    "tool_use": tool_use,
    "analytics": analytics,
    "critic": critic,
}

# Which agent each metric group measures (EV-*, per-agent evaluation).
AGENT_OF_STAGE = {
    "classification": "document_intelligence",
    "extraction": "document_intelligence",
    "discrepancy": "investigation",
    "analytics": "investigation",
    "decision": "investigation",
    "retrieval": "policy_rag",
    "tool_use": "action",
    "critic": "critic",
}


def score_case(case: GoldenCase, out: AgentOutput) -> dict[str, dict[str, float]]:
    scores: dict[str, dict[str, float]] = {}
    for stage, fn in STAGES.items():
        result = fn(case, out)
        if result is not None:
            scores[stage] = result
    return scores


def aggregate(per_case: list[dict[str, dict[str, float]]]) -> dict[str, float]:
    """Mean of each stage metric over the cases that have it; counts are summed."""
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for scores in per_case:
        for stage, metrics in scores.items():
            for name, value in metrics.items():
                key = f"{stage}.{name}"
                sums[key] = sums.get(key, 0.0) + value
                counts[key] = counts.get(key, 0) + 1
    summed = {"discrepancy.critical_misses", "tool_use.forbidden_calls"}
    return {k: (sums[k] if k in summed else sums[k] / counts[k]) for k in sorted(sums)}
