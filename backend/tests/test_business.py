"""Business onboarding and beneficial ownership (KYC-004). No database."""

from __future__ import annotations

from app.agent import policy
from app.agent.crosscheck import normalise_company, ownership_findings, screening_subjects
from app.agent.state import Decision


def _passport(name: str) -> dict:
    return {"doc_type": "passport", "fields": {"full_name": {"value": name}}}


REGISTRY = {
    "company_number": "FC1",
    "name": "Brightwater Foods Limited",
    "status": "active",
    "shareholders": [
        {"name": "Ana Lund", "kind": "person", "percent": 60},
        {"name": "Bo Strand", "kind": "person", "percent": 40},
    ],
}


def _app(**over) -> dict:
    app = {
        "full_name": "Ana Lund",
        "company_name": "Brightwater Foods Ltd",
        "company_number": "FC1",
        "owners": [
            {"full_name": "Ana Lund", "ownership_percent": "60"},
            {"full_name": "Bo Strand", "ownership_percent": "40"},
        ],
    }
    app.update(over)
    return app


def test_clean_business_has_no_findings() -> None:
    docs = [_passport("Ana Lund"), _passport("Bo Strand")]
    assert ownership_findings(_app(), REGISTRY, docs) == []
    assert normalise_company("Brightwater Foods Ltd") == normalise_company(
        "Brightwater Foods Limited"
    )


def test_undeclared_owner_and_missing_identity_request_documents() -> None:
    app = _app(owners=[{"full_name": "Ana Lund", "ownership_percent": "60"}])
    found = ownership_findings(app, REGISTRY, [_passport("Ana Lund")])
    assert {d.field for d in found} == {"business.beneficial_owners", "business.owner_identity"}
    assert policy.rules_decision(found) == Decision.REQUEST_DOCUMENTS
    assert len(policy.document_items(found)) == 2


def test_exactly_25_percent_is_not_a_beneficial_owner() -> None:
    registry = {
        **REGISTRY,
        "shareholders": [
            {"name": "Ana Lund", "kind": "person", "percent": 75},
            {"name": "Cy Berg", "kind": "person", "percent": 25},
        ],
    }
    app = _app(owners=[{"full_name": "Ana Lund", "ownership_percent": "75"}])
    assert ownership_findings(app, registry, [_passport("Ana Lund")]) == []


def test_corporate_owner_and_unknown_company_escalate() -> None:
    registry = {
        **REGISTRY,
        "shareholders": [
            {"name": "Ana Lund", "kind": "person", "percent": 40},
            {"name": "Nominees SA", "kind": "company", "percent": 60},
        ],
    }
    app = _app(owners=[{"full_name": "Ana Lund", "ownership_percent": "40"}])
    found = ownership_findings(app, registry, [_passport("Ana Lund")])
    assert [d.field for d in found] == ["business.ownership_structure"]
    assert policy.rules_decision(found) == Decision.ESCALATE
    missing = ownership_findings(_app(), None, [])
    assert [d.field for d in missing] == ["business.registry_record"]
    assert policy.rules_decision(missing) == Decision.ESCALATE


def test_everyone_relevant_is_screened_once() -> None:
    registry = {
        **REGISTRY,
        "shareholders": [
            *REGISTRY["shareholders"],
            {"name": "Hidden Co", "kind": "company", "percent": 30},
        ],
    }
    names = [s["full_name"] for s in screening_subjects(_app(), registry)]
    assert names == ["Ana Lund", "Bo Strand", "Hidden Co", "Brightwater Foods Ltd"]
