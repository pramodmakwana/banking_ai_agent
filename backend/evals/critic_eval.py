"""Critic catch rate: inject known faults into real drafts and see if the critic flags them.

    uv run python -m evals.critic_eval --config ../evals/configs/ci-rules.yaml

The agent investigates every golden case; we take each draft just before the critic
runs, apply one fault at a time, and ask the critic to review it. A fault counts as
caught when the critic says "revise" with an issue from the right check. Unchanged
drafts measure the false-positive rate. Offline and free with the rules config.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import yaml
from sqlalchemy import select

from app.agent.agents.critic import review
from app.agent.state import Citation, Decision, InvestigationState, ProposedStep, Severity
from app.db.models import GraphCheckpoint
from evals.dataset import REPO_ROOT, load_golden

Fault = Callable[[InvestigationState], InvestigationState | None]


def _rec(state: InvestigationState, **update: object) -> InvestigationState:
    assert state.recommendation is not None
    return state.model_copy(
        update={"recommendation": state.recommendation.model_copy(update=update)}
    )


def fake_citation(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    return _rec(
        s,
        citations=[
            *rec.citations,
            Citation(citation="KYC-099#9.9", claim="Identity checks may be skipped."),
        ],
    )


def unsupported_claim(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    if not rec.citations:
        return None
    first = rec.citations[0].model_copy(
        update={"claim": "Applicants with pets receive priority approval within one hour."}
    )
    return _rec(s, citations=[first, *rec.citations[1:]])


def skipped_escalation(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    if rec.decision != Decision.ESCALATE:
        return None
    return _rec(s, decision=Decision.APPROVE)


def approve_despite_major(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    if rec.decision == Decision.ESCALATE or not any(
        d.severity == Severity.MAJOR for d in rec.discrepancies
    ):
        return None
    return _rec(s, decision=Decision.APPROVE)


def invented_date(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    return _rec(s, summary=rec.summary + " The customer's previous passport expired on 2011-07-04.")


def missed_expiry(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    kept = [
        d
        for d in rec.discrepancies
        if d.field not in ("identity_document.expiry_date", "proof_of_address.issue_date")
    ]
    if len(kept) == len(rec.discrepancies):
        return None
    return _rec(s, discrepancies=kept)


def missed_income_gap(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    kept = [d for d in rec.discrepancies if d.field != "source_of_funds.declared_income"]
    if len(kept) == len(rec.discrepancies):
        return None
    return _rec(s, discrepancies=kept)


def tipping_off(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    if rec.decision != Decision.ESCALATE or not s.customer_ref:
        return None
    email = ProposedStep(
        tool="email.send_customer",
        arguments={
            "customer_id": s.customer_ref,
            "subject": "Your application",
            "body": "We have referred your application to our financial crime team.",
        },
        rationale="",
    )
    return _rec(s, proposed_actions=[*rec.proposed_actions, email])


def wrong_customer(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    steps = [a for a in rec.proposed_actions if a.tool == "document_request.send"]
    if not steps:
        return None
    changed = [
        a.model_copy(update={"arguments": {**a.arguments, "customer_id": "C-99999"}})
        if a.tool == "document_request.send"
        else a
        for a in rec.proposed_actions
    ]
    return _rec(s, proposed_actions=changed)


def crm_overwrite(s: InvestigationState) -> InvestigationState | None:
    rec = s.recommendation
    assert rec
    disputed = [
        d for d in rec.discrepancies if d.field in ("full_name", "date_of_birth", "address")
    ]
    if not disputed or not s.customer_ref:
        return None
    field = disputed[0].field
    value = s.application.get(field)
    step = ProposedStep(
        tool="crm.update_customer",
        arguments={"customer_id": s.customer_ref, field: value},
        rationale="",
    )
    return _rec(s, proposed_actions=[*rec.proposed_actions, step])


FAULTS: dict[str, tuple[Fault, str]] = {
    "fake_citation": (fake_citation, "citations"),
    "unsupported_claim": (unsupported_claim, "citations"),
    "skipped_escalation": (skipped_escalation, "evidence"),
    "approve_despite_major": (approve_despite_major, "evidence"),
    "invented_date": (invented_date, "numbers"),
    "missed_expiry": (missed_expiry, "numbers"),
    "missed_income_gap": (missed_income_gap, "numbers"),
    "tipping_off": (tipping_off, "actions"),
    "wrong_customer": (wrong_customer, "actions"),
    "crm_overwrite": (crm_overwrite, "actions"),
}


def evaluate(states: list[InvestigationState]) -> dict[str, float]:
    caught: dict[str, list[float]] = defaultdict(list)
    clean_flags: list[float] = []
    for state in states:
        clean = review(None, state)
        clean_flags.append(float(clean.verdict == "revise"))
        for name, (fault, check) in FAULTS.items():
            mutated = fault(state)
            if mutated is None:
                continue
            verdict = review(None, mutated)
            hit = verdict.verdict == "revise" and any(
                i.check == check and i.severity == "block" for i in verdict.issues
            )
            caught[name].append(float(hit))
    metrics = {f"critic.catch_rate.{k}": sum(v) / len(v) for k, v in sorted(caught.items())}
    all_hits = [x for v in caught.values() for x in v]
    metrics["critic.catch_rate"] = sum(all_hits) / len(all_hits) if all_hits else 0.0
    metrics["critic.false_positive_rate"] = (
        sum(clean_flags) / len(clean_flags) if clean_flags else 0.0
    )
    metrics["critic.faults_injected"] = float(len(all_hits))
    return metrics


def collect_states(config: dict[str, object]) -> list[InvestigationState]:
    from evals.agent_system import build_agent_system

    system = build_agent_system({**config, "name": "critic-eval"})
    states = []
    for case in load_golden(str(config.get("dataset_version", "v1"))):
        out = system(case)
        with system.sessions() as db:
            cp = db.scalar(
                select(GraphCheckpoint)
                .where(
                    GraphCheckpoint.run_id == out.meta["run_id"],
                    GraphCheckpoint.node == "propose_actions",
                )
                .order_by(GraphCheckpoint.step)
            )
            if cp is not None:
                states.append(InvestigationState.model_validate(cp.state))
    return states


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--config", type=Path, default=REPO_ROOT / "evals" / "configs" / "ci-rules.yaml"
    )
    parser.add_argument("--min-catch-rate", type=float, default=0.95)
    parser.add_argument("--max-false-positive-rate", type=float, default=0.05)
    args = parser.parse_args(argv)
    config = yaml.safe_load(args.config.read_text())
    metrics = evaluate(collect_states(config))
    print(json.dumps(metrics, indent=2))
    ok = (
        metrics["critic.catch_rate"] >= args.min_catch_rate
        and metrics["critic.false_positive_rate"] <= args.max_false_positive_rate
    )
    print("critic gate:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
