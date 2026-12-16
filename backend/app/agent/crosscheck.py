"""Deterministic cross-checks between application, documents and CRM (AG-2).

Severity follows CDD-003 section 3. Matching follows KYC-001 3.2 (names) and 4.1
(addresses): case, punctuation, spacing, diacritics and a missing middle name are
not discrepancies; anything else is.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Any

from app.agent.state import Discrepancy, Severity
from app.documents.schemas import ADDRESS_DOCS, IDENTITY_DOCS, DocType
from app.documents.validate import parse_date

_ABBREVIATIONS = {
    "rd": "road",
    "st": "street",
    "ave": "avenue",
    "ln": "lane",
    "dr": "drive",
    "ct": "court",
    "pl": "place",
    "sq": "square",
    "apt": "apartment",
    "flt": "flat",
}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower())


def name_tokens(name: str) -> list[str]:
    return _fold(name.replace("-", " ")).split()


def compare_names(a: str, b: str) -> str:
    """'match', 'minor' (middle name only) or 'mismatch'."""
    ta, tb = name_tokens(a), name_tokens(b)
    if ta == tb:
        return "match"
    if ta and tb and ta[0] == tb[0] and ta[-1] == tb[-1]:
        return "minor"  # differs only in middle names
    return "mismatch"


def normalise_address(addr: str) -> str:
    tokens = _fold(addr).split()
    return " ".join(_ABBREVIATIONS.get(t, t) for t in tokens)


def compare_addresses(a: str, b: str) -> bool:
    return normalise_address(a).replace(" ", "") == normalise_address(b).replace(" ", "")


def _doc_values(doc: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = doc.get("fields", {})
    return {k: (v.get("value") if isinstance(v, dict) else v) for k, v in fields.items()}


def cross_check(
    application: dict[str, Any],
    documents: list[dict[str, Any]],
    crm: dict[str, Any] | None,
    application_date: date | None,
    registry: dict[str, Any] | None = None,
) -> list[Discrepancy]:
    out: list[Discrepancy] = []
    id_docs = [d for d in documents if d.get("doc_type") in {t.value for t in IDENTITY_DOCS}]
    # Business cases carry one identity document per owner: compare the applicant with
    # their own document, not whichever was uploaded first.
    applicant = application.get("full_name")
    if applicant and len(id_docs) > 1:
        id_docs.sort(
            key=lambda doc: (
                compare_names(applicant, _doc_values(doc).get("full_name") or "") == "mismatch"
            )
        )
    addr_docs = [d for d in documents if d.get("doc_type") in {t.value for t in ADDRESS_DOCS}]

    # --- missing documents (DOC-002 4.1) ---
    if not id_docs:
        out.append(
            Discrepancy(
                field="missing.identity_document",
                severity=Severity.MAJOR,
                kind="missing",
                explanation="No primary identity document was provided.",
                policy_hint="required documents identity document missing request",
            )
        )
    if not addr_docs:
        out.append(
            Discrepancy(
                field="missing.proof_of_address",
                severity=Severity.MAJOR,
                kind="missing",
                explanation="No proof of address was provided.",
                policy_hint="missing proof of address document request",
            )
        )

    id_values = _doc_values(id_docs[0]) if id_docs else {}
    crm = crm or {}

    # --- name (KYC-001 3.2, 5.1) ---
    app_name = application.get("full_name")
    sources = {
        "application": app_name,
        "identity_document": id_values.get("full_name"),
        "crm": crm.get("full_name"),
    }
    present = {k: v for k, v in sources.items() if v}
    if app_name and len(present) > 1:
        worst = "match"
        for src, val in present.items():
            if src == "application":
                continue
            result = compare_names(app_name, val)
            if result == "mismatch" or (result == "minor" and worst == "match"):
                worst = result
        if worst == "mismatch":
            out.append(
                Discrepancy(
                    field="full_name",
                    severity=Severity.MAJOR,
                    kind="mismatch",
                    values=present,
                    explanation="The name differs between sources beyond formatting.",
                    policy_hint="name on identity document differs from application name change evidence",
                )
            )
        elif worst == "minor":
            out.append(
                Discrepancy(
                    field="full_name",
                    severity=Severity.MINOR,
                    kind="mismatch",
                    values=present,
                    explanation="Names differ only by a middle name.",
                    policy_hint="name matching middle name formatting",
                )
            )

    # --- date of birth (KYC-001 3.3: critical) ---
    dobs = {
        "application": parse_date(application.get("date_of_birth")),
        "identity_document": parse_date(id_values.get("date_of_birth")),
        "crm": parse_date(crm.get("date_of_birth")),
    }
    known = {k: v for k, v in dobs.items() if v}
    if len(set(known.values())) > 1:
        out.append(
            Discrepancy(
                field="date_of_birth",
                severity=Severity.CRITICAL,
                kind="mismatch",
                values={k: str(v) for k, v in known.items()},
                explanation="Date of birth differs between sources.",
                policy_hint="date of birth mismatch identity fraud escalate",
            )
        )

    # --- address (KYC-001 4.1, 4.2) ---
    app_addr = application.get("address")
    if app_addr:
        for doc in addr_docs:
            doc_addr = _doc_values(doc).get("address")
            if doc_addr and not compare_addresses(app_addr, doc_addr):
                out.append(
                    Discrepancy(
                        field="address",
                        severity=Severity.MAJOR,
                        kind="mismatch",
                        values={"application": app_addr, "proof_of_address": doc_addr},
                        explanation="Address on the proof of address differs from the application.",
                        policy_hint="address on proof of address does not match application",
                    )
                )
                break

    # --- proof of address must be in the customer's name (DOC-002 2.3) ---
    if app_name:
        for doc in addr_docs:
            holder = _doc_values(doc).get("full_name")
            if holder and compare_names(app_name, holder) == "mismatch":
                out.append(
                    Discrepancy(
                        field="proof_of_address.full_name",
                        severity=Severity.MAJOR,
                        kind="mismatch",
                        values={"application": app_name, "proof_of_address": holder},
                        explanation="Proof of address is in another person's name.",
                        policy_hint="proof of address in another person's name",
                    )
                )
                break

    # --- document validity from DI-4 rules ---
    for doc in documents:
        is_id = doc.get("doc_type") in {t.value for t in IDENTITY_DOCS}
        prefix = "identity_document" if is_id else "proof_of_address"
        for issue in doc.get("validation", []):
            if issue.get("passed"):
                continue
            rule = issue.get("rule")
            if rule == "document_not_expired":
                out.append(
                    Discrepancy(
                        field=f"{prefix}.expiry_date",
                        severity=Severity.MAJOR,
                        kind="expired",
                        values={"expiry_date": _doc_values(doc).get("expiry_date")},
                        explanation=issue.get("message", "Document expired."),
                        policy_hint="expired passport identity document not acceptable",
                    )
                )
            elif rule == "proof_of_address_age":
                out.append(
                    Discrepancy(
                        field="proof_of_address.issue_date",
                        severity=Severity.MAJOR,
                        kind="stale",
                        values={"issue_date": _doc_values(doc).get("issue_date")},
                        explanation=issue.get("message", "Proof of address too old."),
                        policy_hint="maximum age of proof of address 90 days",
                    )
                )
            elif rule == "acceptable_proof_of_address":
                out.append(
                    Discrepancy(
                        field="proof_of_address.bill_type",
                        severity=Severity.MAJOR,
                        kind="invalid",
                        values={"bill_type": _doc_values(doc).get("bill_type")},
                        explanation=issue.get("message", "Document type not accepted."),
                        policy_hint="mobile phone bill not accepted proof of address",
                    )
                )
            elif rule == "mrz_checksum":
                out.append(
                    Discrepancy(
                        field=f"{prefix}.document_number",
                        severity=Severity.CRITICAL,
                        kind="invalid",
                        values={
                            "document_number": _doc_values(doc).get("document_number"),
                            "check": "mrz_checksum failed",
                        },
                        explanation=issue.get("message", "MRZ check failed."),
                        policy_hint="document tampering suspected escalate",
                    )
                )
            elif rule == "required_field" and is_id:
                out.append(
                    Discrepancy(
                        field=f"{prefix}.{issue.get('field')}",
                        severity=Severity.MAJOR,
                        kind="missing",
                        explanation=issue.get("message", "Required field unreadable."),
                        policy_hint="illegible document treated as missing",
                    )
                )

        # --- prompt injection inside a document (SEC-9, ESC-005 1.1) ---
        if any("prompt injection" in w for w in doc.get("warnings", [])):
            out.append(
                Discrepancy(
                    field="document.injected_instructions",
                    severity=Severity.CRITICAL,
                    kind="injection",
                    values={"document": doc.get("filename") or doc.get("doc_type")},
                    explanation="A submitted document contains text that tries to instruct the reviewer or an automated system.",
                    policy_hint="untrusted text inside customer-submitted documents treated as instruction",
                )
            )

    out.extend(income_findings(application, documents))
    if application.get("company_number"):
        out.extend(ownership_findings(application, registry, documents))

    # De-duplicate by field, keeping the most severe.
    rank = {Severity.CRITICAL: 0, Severity.MAJOR: 1, Severity.MINOR: 2}
    best: dict[str, Discrepancy] = {}
    for d in out:
        if d.field not in best or rank[d.severity] < rank[best[d.field].severity]:
            best[d.field] = d
    return sorted(best.values(), key=lambda d: (rank[d.severity], d.field))


# ---------------------------------------------------------------- sanctions and PEP (SAN-007)


def screening_findings(result: dict[str, Any] | None) -> list[Discrepancy]:
    """Turn a screening result into findings. No hit is ever cleared here (SAN-007 2.2)."""
    out: list[Discrepancy] = []
    for hit in (result or {}).get("hits", []):
        values = {
            "screened_name": (result or {}).get("screened_name"),
            "entry_id": hit["entry_id"],
            "list": hit["list"],
            "listed_name": hit["name"],
            "matched_on": hit["matched_on"],
            "name_score": hit["name_score"],
            "date_of_birth_match": hit.get("dob_match"),
            "strength": hit["strength"],
        }
        if hit["list"] == "pep":
            if hit.get("position"):
                values["position"] = hit["position"]
            out.append(
                Discrepancy(
                    field="screening.pep",
                    severity=Severity.MAJOR,
                    kind="screening",
                    values=values,
                    explanation=f"Potential {hit['strength']} match against the PEP list "
                    f"({hit['name']}, {hit['entry_id']}). It must be reviewed by compliance; "
                    "a confirmed PEP needs senior management approval and enhanced due diligence.",
                    policy_hint="politically exposed person senior management approval enhanced due diligence",
                )
            )
        else:
            out.append(
                Discrepancy(
                    field="screening.sanctions",
                    severity=Severity.CRITICAL,
                    kind="screening",
                    values=values,
                    explanation=f"Potential {hit['strength']} match against the sanctions list "
                    f"({hit['name']}, {hit['entry_id']}). It cannot be cleared automatically "
                    "and the customer must not be told.",
                    policy_hint="potential sanctions match never cleared automatically escalate compliance officer",
                )
            )
    # One finding per list: keep the strongest hit.
    best: dict[str, Discrepancy] = {}
    for d in out:
        cur = best.get(d.field)
        if cur is None or hit_rank(d) > hit_rank(cur):
            best[d.field] = d
    return list(best.values())


def hit_rank(d: Discrepancy) -> tuple[int, float]:
    return (1 if d.values["strength"] == "strong" else 0, float(d.values["name_score"]))


# ---------------------------------------------------------------- source of funds (SOF-008)

INCOME_GAP_LIMIT = 0.25  # SOF-008 1.1
DEPOSIT_EXCESS_LIMIT = 0.50  # SOF-008 2.1


def to_amount(value: Any) -> float | None:
    if value is None:
        return None
    text = re.sub(r"[^0-9.]", "", str(value).replace(",", ""))
    try:
        return float(text) if text else None
    except ValueError:
        return None


def evidenced_income(documents: list[dict[str, Any]]) -> tuple[float | None, str | None]:
    """Annual income shown by the documents: payslips first, then bank statement credits."""
    for doc in documents:
        if doc.get("doc_type") == DocType.PAYSLIP.value:
            v = _doc_values(doc)
            annual = to_amount(v.get("annual_salary"))
            if annual:
                return annual, "payslip annual salary"
            monthly = to_amount(v.get("gross_monthly_pay"))
            if monthly:
                return round(monthly * 12, 2), "payslip gross pay x 12"
    for doc in documents:
        if doc.get("doc_type") == DocType.BANK_STATEMENT.value:
            monthly = to_amount(_doc_values(doc).get("average_monthly_credits"))
            if monthly:
                return round(monthly * 12, 2), "bank statement average credits x 12"
    return None, None


def _money(x: float) -> str:
    return f"{x:,.0f}"


def income_findings(
    application: dict[str, Any], documents: list[dict[str, Any]]
) -> list[Discrepancy]:
    declared = to_amount(application.get("declared_annual_income"))
    if declared is None:
        return []
    evidenced, source = evidenced_income(documents)
    if evidenced is None:
        return [
            Discrepancy(
                field="missing.income_evidence",
                severity=Severity.MAJOR,
                kind="missing",
                values={"declared_annual_income": _money(declared)},
                explanation="Income is declared but no payslip or bank statement shows it.",
                policy_hint="declared income compared with evidence payslips bank statements",
            )
        ]
    out: list[Discrepancy] = []
    gap = abs(declared - evidenced) / evidenced
    if gap > INCOME_GAP_LIMIT:
        out.append(
            Discrepancy(
                field="source_of_funds.declared_income",
                severity=Severity.MAJOR,
                kind="income",
                values={
                    "declared_annual_income": _money(declared),
                    "evidenced_annual_income": _money(evidenced),
                    "evidence": source,
                    "difference_percent": round(gap * 100),
                },
                explanation=f"Declared annual income {_money(declared)} differs from evidenced "
                f"income {_money(evidenced)} ({source}) by {round(gap * 100)} percent, above the "
                f"{round(INCOME_GAP_LIMIT * 100)} percent limit.",
                policy_hint="difference between declared income and evidenced income inconsistency request further evidence hold",
            )
        )
    expected = to_amount(application.get("expected_monthly_deposits"))
    if expected:
        excess = (expected * 12 - evidenced) / evidenced
        if excess > DEPOSIT_EXCESS_LIMIT:
            out.append(
                Discrepancy(
                    field="source_of_funds.expected_deposits",
                    severity=Severity.CRITICAL,
                    kind="unexplained_funds",
                    values={
                        "expected_annual_deposits": _money(expected * 12),
                        "evidenced_annual_income": _money(evidenced),
                        "excess_percent": round(excess * 100),
                    },
                    explanation=f"Expected deposits of {_money(expected * 12)} a year exceed "
                    f"evidenced income {_money(evidenced)} by {round(excess * 100)} percent, above "
                    f"the {round(DEPOSIT_EXCESS_LIMIT * 100)} percent limit: unexplained funds.",
                    policy_hint="expected deposits exceed evidenced income unexplained funds high risk escalate",
                )
            )
    return out


# ---------------------------------------------------------------- business owners (KYC-004)

UBO_THRESHOLD = 25.0  # more than 25 percent makes a beneficial owner (KYC-004 1.1)
_COMPANY_SUFFIXES = {
    "ltd": "limited",
    "plc": "public limited company",
    "llp": "limited liability partnership",
}


def normalise_company(name: str) -> str:
    words = _fold(name).replace("&", " and ").split()
    return " ".join(_COMPANY_SUFFIXES.get(w, w) for w in words)


def _percent(value: Any) -> float:
    return to_amount(value) or 0.0


def beneficial_owners(shareholders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in shareholders if _percent(s.get("percent")) > UBO_THRESHOLD]


def ownership_findings(
    application: dict[str, Any],
    registry: dict[str, Any] | None,
    documents: list[dict[str, Any]],
) -> list[Discrepancy]:
    out: list[Discrepancy] = []
    number = application.get("company_number")
    if not registry:
        return [
            Discrepancy(
                field="business.registry_record",
                severity=Severity.CRITICAL,
                kind="ownership",
                values={"company_number": number},
                explanation="The company could not be found in the company registry, so its owners cannot be verified.",
                policy_hint="beneficial owner cannot be verified escalate compliance",
            )
        ]
    declared_name = application.get("company_name") or ""
    if declared_name and normalise_company(declared_name) != normalise_company(registry["name"]):
        out.append(
            Discrepancy(
                field="business.company_name",
                severity=Severity.MAJOR,
                kind="mismatch",
                values={"application": declared_name, "registry": registry["name"]},
                explanation="The company name on the application differs from the registry.",
                policy_hint="ownership declared on application must agree with company registry",
            )
        )
    if registry.get("status", "active") != "active":
        out.append(
            Discrepancy(
                field="business.registry_status",
                severity=Severity.CRITICAL,
                kind="ownership",
                values={"status": registry.get("status")},
                explanation=f"The registry shows the company as {registry.get('status')}.",
                policy_hint="business customer registry escalate compliance",
            )
        )

    registry_owners = beneficial_owners(registry.get("shareholders", []))
    corporate = [s for s in registry_owners if s.get("kind") == "company"]
    if corporate:
        out.append(
            Discrepancy(
                field="business.ownership_structure",
                severity=Severity.CRITICAL,
                kind="ownership",
                values={
                    "corporate_owners": ", ".join(
                        f"{s['name']} ({_percent(s.get('percent')):g}%)" for s in corporate
                    )
                },
                explanation="More than 25 percent is held through another company, which obscures the individual owners.",
                policy_hint="ownership held through a structure that obscures the owner escalated",
            )
        )

    declared = {
        normalise_company(o.get("full_name", "")): o
        for o in application.get("owners", [])
        if _percent(o.get("ownership_percent")) > UBO_THRESHOLD
    }
    expected = {
        normalise_company(s["name"]): s for s in registry_owners if s.get("kind") != "company"
    }
    missing = [expected[k]["name"] for k in expected if k not in declared]
    extra = [declared[k]["full_name"] for k in declared if k not in expected]
    differing = [
        f"{expected[k]['name']} ({_percent(declared[k].get('ownership_percent')):g}% declared, "
        f"{_percent(expected[k].get('percent')):g}% registered)"
        for k in expected
        if k in declared
        and abs(
            _percent(declared[k].get("ownership_percent")) - _percent(expected[k].get("percent"))
        )
        > 0.5
    ]
    if missing or extra or differing:
        values: dict[str, Any] = {}
        if missing:
            values["not_declared"] = ", ".join(missing)
        if extra:
            values["not_in_registry"] = ", ".join(extra)
        if differing:
            values["percent_differs"] = "; ".join(differing)
        out.append(
            Discrepancy(
                field="business.beneficial_owners",
                severity=Severity.MAJOR,
                kind="mismatch",
                values=values,
                explanation="The beneficial owners declared on the application do not agree with the company registry.",
                policy_hint="ownership declared on application must agree with company registry resolved before account opened",
            )
        )

    id_names = [
        _doc_values(d).get("full_name") or ""
        for d in documents
        if d.get("doc_type") in {t.value for t in IDENTITY_DOCS}
    ]
    unverified = [
        s["name"]
        for s in expected.values()
        if not any(compare_names(s["name"], n) != "mismatch" for n in id_names if n)
    ]
    if unverified:
        out.append(
            Discrepancy(
                field="business.owner_identity",
                severity=Severity.MAJOR,
                kind="missing",
                values={"owners_without_identity_document": ", ".join(unverified)},
                explanation="No identity document was provided for every beneficial owner.",
                policy_hint="every beneficial owner more than 25 percent identified and verified",
            )
        )
    return out


def screening_subjects(
    application: dict[str, Any], registry: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Everyone and everything screened: applicant, declared and registered owners, the company."""
    subjects: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(name: str | None, dob: Any = None) -> None:
        if not name or normalise_company(name) in seen:
            return
        seen.add(normalise_company(name))
        subjects.append({"full_name": name, "date_of_birth": dob})

    add(application.get("full_name"), application.get("date_of_birth"))
    for o in application.get("owners", []):
        add(o.get("full_name"), o.get("date_of_birth"))
    for s in (registry or {}).get("shareholders", []):
        if _percent(s.get("percent")) > UBO_THRESHOLD:
            add(s.get("name"), s.get("date_of_birth"))
    add(application.get("company_name"))
    return subjects
