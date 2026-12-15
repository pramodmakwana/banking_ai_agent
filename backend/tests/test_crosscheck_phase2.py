"""Sanctions/PEP findings (SAN-007) and source-of-funds checks (SOF-008). No database."""

from __future__ import annotations

from app.agent import policy
from app.agent.crosscheck import evidenced_income, income_findings, screening_findings
from app.agent.state import Decision, Severity


def _doc(doc_type: str, **fields: str) -> dict:
    return {"doc_type": doc_type, "fields": {k: {"value": v} for k, v in fields.items()}}


def test_payslip_beats_statement_and_formats_are_parsed() -> None:
    docs = [
        _doc("bank_statement", average_monthly_credits="2,000"),
        _doc("payslip", gross_monthly_pay="£4,000.00"),
    ]
    assert evidenced_income(docs) == (48000.0, "payslip gross pay x 12")
    assert evidenced_income([docs[0]])[0] == 24000.0


def test_income_gap_limit_is_strictly_more_than_25_percent() -> None:
    docs = [_doc("payslip", gross_monthly_pay="4000")]
    assert income_findings({"declared_annual_income": "60000"}, docs) == []  # exactly 25%
    found = income_findings({"declared_annual_income": "60001"}, docs)
    assert [d.field for d in found] == ["source_of_funds.declared_income"]
    assert policy.rules_decision(found) == Decision.HOLD


def test_unexplained_deposits_escalate() -> None:
    docs = [_doc("payslip", gross_monthly_pay="4000")]
    found = income_findings(
        {"declared_annual_income": "48000", "expected_monthly_deposits": "6500"}, docs
    )
    assert [(d.field, d.severity) for d in found] == [
        ("source_of_funds.expected_deposits", Severity.CRITICAL)
    ]
    assert policy.rules_decision(found) == Decision.ESCALATE


def test_missing_income_evidence_requests_documents() -> None:
    found = income_findings({"declared_annual_income": "40000"}, [])
    assert [d.field for d in found] == ["missing.income_evidence"]
    assert policy.rules_decision(found) == Decision.REQUEST_DOCUMENTS
    assert policy.document_items(found)


def test_no_declared_income_means_no_check() -> None:
    assert income_findings({}, [_doc("payslip", gross_monthly_pay="1")]) == []


def _hit(entry: str, lst: str, strength: str, score: float) -> dict:
    return {
        "entry_id": entry,
        "list": lst,
        "name": "Listed Person",
        "matched_on": "Listed Person",
        "name_score": score,
        "dob_match": strength == "strong",
        "strength": strength,
    }


def test_any_screening_hit_escalates_and_strongest_wins() -> None:
    found = screening_findings(
        {
            "hits": [
                _hit("SAN-1", "sanctions", "weak", 0.95),
                _hit("SAN-2", "sanctions", "strong", 0.85),
            ]
        }
    )
    assert len(found) == 1 and found[0].values["entry_id"] == "SAN-2"
    assert policy.rules_decision(found) == Decision.ESCALATE
    pep = screening_findings({"hits": [_hit("PEP-1", "pep", "weak", 0.81)]})
    assert pep[0].field == "screening.pep" and policy.rules_decision(pep) == Decision.ESCALATE
    assert screening_findings({"hits": []}) == [] and screening_findings(None) == []
