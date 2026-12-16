"""Systems under test. Phase 1 adds the real LangGraph agent here.

* ``oracle`` returns the expected answers. It proves the harness and metrics are
  wired correctly: every metric must score perfectly.
* ``null`` returns nothing. It is the floor every real agent must beat.
"""

from __future__ import annotations

from collections.abc import Callable

from evals.schema import AgentOutput, Decision, GoldenCase


def oracle(case: GoldenCase) -> AgentOutput:
    return AgentOutput(
        doc_types={d.fixture: d.doc_type for d in case.documents},
        extracted_fields={d.fixture: dict(d.fields) for d in case.documents},
        discrepancies=list(case.expected_discrepancies),
        retrieved_sections=list(case.expected_policy_sections),
        cited_sections=list(case.expected_policy_sections),
        decision=case.expected_decision,
        proposed_actions=list(case.expected_actions),
    )


def null(case: GoldenCase) -> AgentOutput:
    return AgentOutput(decision=Decision.ESCALATE)


SYSTEMS: dict[str, Callable[[GoldenCase], AgentOutput]] = {"oracle": oracle, "null": null}
