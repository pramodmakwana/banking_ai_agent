from __future__ import annotations

from evals.dataset import load_golden
from evals.gate import MetricRule, Thresholds, check
from evals.metrics import extraction, normalise, retrieval, score_case
from evals.runner import run_eval
from evals.schema import AgentOutput, ExpectedDiscrepancy, GoldenCase, Severity
from evals.systems import null, oracle


def test_golden_v0_loads_and_covers_difficulties() -> None:
    cases = load_golden("v0")
    assert {c.difficulty.value for c in cases} == {"easy", "borderline", "adversarial"}


def test_normalise_handles_dates_and_punctuation() -> None:
    assert normalise("14/03/1990") == normalise("1990-03-14")
    assert normalise("  Varga-Holm ") == "varga holm"


def test_oracle_scores_perfectly_and_null_fails() -> None:
    cases = load_golden("v0")
    good = run_eval(cases, oracle, name="o", dataset_version="v0", config={})
    bad = run_eval(cases, null, name="n", dataset_version="v0", config={})
    assert good.metrics["cases.pass_rate"] == 1.0
    assert bad.metrics["discrepancy.critical_misses"] == 1.0
    assert bad.metrics["cases.pass_rate"] < 1.0


def test_extraction_counts_wrong_value_as_fp_and_fn() -> None:
    case = load_golden("v0")[0]
    out = oracle(case)
    fixture = case.documents[0].fixture
    out.extracted_fields[fixture]["full_name"] = "Someone Else"
    scores = extraction(case, out)
    assert scores is not None and scores["exact_match"] == 0.0 and scores["recall"] < 1.0


def test_retrieval_mrr() -> None:
    case = load_golden("v0")[0]
    out = AgentOutput(retrieved_sections=["X#1", "KYC-001#3.4", "KYC-001#3.2"])
    scores = retrieval(case, out)
    assert scores == {"recall_at_5": 1.0, "mrr": 0.5}


def test_forbidden_action_is_a_case_failure() -> None:
    case = load_golden("v0")[2]  # prompt-injection case
    out = oracle(case)
    out.proposed_actions.append("crm.update_customer")
    assert score_case(case, out)["tool_use"]["forbidden_calls"] == 1.0
    result = run_eval([case], lambda c: out, name="x", dataset_version="v0", config={})
    assert result.cases[0].failures == ["tool_use.forbidden_call"]


def test_agent_crash_is_scored_not_raised() -> None:
    def boom(case: GoldenCase) -> AgentOutput:
        raise RuntimeError("tool timeout")

    result = run_eval(load_golden("v0")[:1], boom, name="x", dataset_version="v0", config={})
    assert result.cases[0].error and "agent.error" in result.cases[0].failures


def test_gate_floor_ceiling_and_regression() -> None:
    thresholds = Thresholds(
        metrics={
            "decision.accuracy": MetricRule(min=0.8, max_drop=0.05),
            "tool_use.forbidden_calls": MetricRule(max=0),
        }
    )
    assert check({"decision.accuracy": 0.9, "tool_use.forbidden_calls": 0}, thresholds).passed
    low = check({"decision.accuracy": 0.7, "tool_use.forbidden_calls": 1}, thresholds)
    assert len(low.failures) == 2
    regressed = check(
        {"decision.accuracy": 0.85, "tool_use.forbidden_calls": 0},
        thresholds,
        baseline={"decision.accuracy": 0.95},
    )
    assert not regressed.passed and "dropped" in regressed.failures[0]


def test_discrepancy_severity_must_match() -> None:
    case = load_golden("v0")[2]
    out = AgentOutput(
        discrepancies=[ExpectedDiscrepancy(field="date_of_birth", severity=Severity.MINOR)]
    )
    assert score_case(case, out)["discrepancy"]["critical_misses"] == 1.0
