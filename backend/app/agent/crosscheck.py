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
from app.documents.schemas import ADDRESS_DOCS, IDENTITY_DOCS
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
) -> list[Discrepancy]:
    out: list[Discrepancy] = []
    id_docs = [d for d in documents if d.get("doc_type") in {t.value for t in IDENTITY_DOCS}]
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

    # De-duplicate by field, keeping the most severe.
    rank = {Severity.CRITICAL: 0, Severity.MAJOR: 1, Severity.MINOR: 2}
    best: dict[str, Discrepancy] = {}
    for d in out:
        if d.field not in best or rank[d.severity] < rank[best[d.field].severity]:
            best[d.field] = d
    return sorted(best.values(), key=lambda d: (rank[d.severity], d.field))
