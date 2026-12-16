"""Deterministic validation of extracted fields (DI-4)."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from app.documents.schemas import ADDRESS_DOCS, IDENTITY_DOCS, DocType, ValidationIssue

REQUIRED: dict[DocType, list[str]] = {
    DocType.PASSPORT: ["full_name", "date_of_birth", "document_number", "expiry_date"],
    DocType.DRIVING_LICENCE: ["full_name", "date_of_birth", "document_number", "expiry_date"],
    DocType.NATIONAL_ID: ["full_name", "date_of_birth", "document_number", "expiry_date"],
    DocType.UTILITY_BILL: ["full_name", "address", "issue_date"],
    DocType.BANK_STATEMENT: ["full_name", "address", "issue_date"],
    DocType.PAYSLIP: ["full_name", "employer", "issue_date"],
}
DATE_FIELDS = {"date_of_birth", "issue_date", "expiry_date"}
PROOF_OF_ADDRESS_MAX_DAYS = 90  # DOC-002 2.1
NEAR_EXPIRY_DAYS = 30  # DOC-002 3.3
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%Y/%m/%d")


def parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def mrz_check_digit(data: str) -> int:
    """ICAO 9303 7-3-1 check digit."""
    weights = (7, 3, 1)
    total = 0
    for i, ch in enumerate(data):
        if ch.isdigit():
            v = int(ch)
        elif ch.isalpha():
            v = ord(ch.upper()) - 55
        else:
            v = 0
        total += v * weights[i % 3]
    return total % 10


def validate_fields(
    doc_type: DocType, values: dict[str, Any], application_date: date | None = None
) -> list[ValidationIssue]:
    today = application_date or date.today()
    issues: list[ValidationIssue] = []

    for field in REQUIRED.get(doc_type, []):
        present = bool(values.get(field))
        issues.append(
            ValidationIssue(
                rule="required_field",
                field=field,
                passed=present,
                message="present" if present else f"{field} missing or unreadable",
            )
        )

    parsed: dict[str, date] = {}
    for field in DATE_FIELDS & values.keys():
        d = parse_date(values[field])
        issues.append(
            ValidationIssue(
                rule="date_format",
                field=field,
                passed=d is not None,
                message="valid date" if d else f"cannot read {field} as a date",
            )
        )
        if d:
            parsed[field] = d

    if "date_of_birth" in parsed:
        dob = parsed["date_of_birth"]
        plausible = date(1900, 1, 1) < dob < today - timedelta(days=16 * 365)
        issues.append(
            ValidationIssue(
                rule="dob_plausible",
                field="date_of_birth",
                passed=plausible,
                message="plausible" if plausible else "date of birth is implausible for an adult",
            )
        )

    if doc_type in IDENTITY_DOCS and "expiry_date" in parsed:
        expiry = parsed["expiry_date"]
        valid = expiry >= today
        issues.append(
            ValidationIssue(
                rule="document_not_expired",
                field="expiry_date",
                passed=valid,
                message=f"valid until {expiry}" if valid else f"expired on {expiry} (DOC-002 3.2)",
            )
        )
        if valid and expiry <= today + timedelta(days=NEAR_EXPIRY_DAYS):
            issues.append(
                ValidationIssue(
                    rule="document_near_expiry",
                    field="expiry_date",
                    passed=True,
                    severity="minor",
                    message=f"expires within {NEAR_EXPIRY_DAYS} days (DOC-002 3.3)",
                )
            )

    if doc_type in ADDRESS_DOCS and "issue_date" in parsed:
        age = (today - parsed["issue_date"]).days
        fresh = 0 <= age <= PROOF_OF_ADDRESS_MAX_DAYS
        issues.append(
            ValidationIssue(
                rule="proof_of_address_age",
                field="issue_date",
                passed=fresh,
                message=f"{age} days old"
                + (
                    ""
                    if fresh
                    else f", over the {PROOF_OF_ADDRESS_MAX_DAYS} day limit (DOC-002 2.1)"
                ),
            )
        )

    if doc_type == DocType.UTILITY_BILL and values.get("bill_type"):
        ok = "mobile" not in str(values["bill_type"]).lower()
        issues.append(
            ValidationIssue(
                rule="acceptable_proof_of_address",
                field="bill_type",
                passed=ok,
                message="acceptable" if ok else "mobile phone bills are not accepted (DOC-002 2.2)",
            )
        )

    mrz = values.get("mrz")
    if doc_type == DocType.PASSPORT and mrz and values.get("document_number"):
        lines = [ln.strip() for ln in str(mrz).splitlines() if ln.strip()]
        if len(lines) >= 2 and len(lines[1]) >= 10:
            number, check = lines[1][:9], lines[1][9]
            ok = check.isdigit() and int(check) == mrz_check_digit(number)
            matches = number.replace("<", "") == re.sub(r"\s", "", str(values["document_number"]))
            issues.append(
                ValidationIssue(
                    rule="mrz_checksum",
                    field="document_number",
                    passed=ok and matches,
                    severity="critical",
                    message="MRZ document number and check digit agree"
                    if ok and matches
                    else "MRZ check digit or document number does not match",
                )
            )
    return issues
