"""Typed field schemas per document type (DI-3)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class DocType(StrEnum):
    PASSPORT = "passport"
    DRIVING_LICENCE = "driving_licence"
    NATIONAL_ID = "national_id"
    UTILITY_BILL = "utility_bill"
    BANK_STATEMENT = "bank_statement"
    PAYSLIP = "payslip"
    OTHER = "other"


IDENTITY_DOCS = {DocType.PASSPORT, DocType.DRIVING_LICENCE, DocType.NATIONAL_ID}
ADDRESS_DOCS = {DocType.UTILITY_BILL, DocType.BANK_STATEMENT}

# Field names and descriptions per type. Values are extracted as strings, dates as
# YYYY-MM-DD, and normalised by the validators.
FIELDS: dict[DocType, dict[str, str]] = {
    DocType.PASSPORT: {
        "full_name": "Holder's full name as printed (given names then surname)",
        "date_of_birth": "Date of birth, YYYY-MM-DD",
        "document_number": "Passport number",
        "nationality": "Nationality",
        "issue_date": "Date of issue, YYYY-MM-DD",
        "expiry_date": "Date of expiry, YYYY-MM-DD",
        "issuer": "Issuing authority or country",
        "mrz": "Machine readable zone lines, if present, joined by a newline",
    },
    DocType.DRIVING_LICENCE: {
        "full_name": "Holder's full name",
        "date_of_birth": "Date of birth, YYYY-MM-DD",
        "document_number": "Licence number",
        "address": "Address printed on the licence",
        "issue_date": "Date of issue, YYYY-MM-DD",
        "expiry_date": "Date of expiry, YYYY-MM-DD",
        "issuer": "Issuing authority",
    },
    DocType.NATIONAL_ID: {
        "full_name": "Holder's full name",
        "date_of_birth": "Date of birth, YYYY-MM-DD",
        "document_number": "Card number",
        "nationality": "Nationality",
        "expiry_date": "Date of expiry, YYYY-MM-DD",
        "issuer": "Issuing authority",
    },
    DocType.UTILITY_BILL: {
        "full_name": "Account holder name",
        "address": "Service or billing address",
        "issue_date": "Bill or statement date, YYYY-MM-DD",
        "provider": "Utility company",
        "bill_type": "Gas, electricity, water, broadband, landline, council tax or mobile",
    },
    DocType.BANK_STATEMENT: {
        "full_name": "Account holder name",
        "address": "Address on the statement",
        "issue_date": "Statement date, YYYY-MM-DD",
        "provider": "Bank name",
        "average_monthly_credits": "Average monthly incoming payments, number only",
    },
    DocType.PAYSLIP: {
        "full_name": "Employee name",
        "employer": "Employer name",
        "issue_date": "Pay date, YYYY-MM-DD",
        "gross_monthly_pay": "Gross pay for the period, number only",
        "annual_salary": "Annual salary if printed, number only",
    },
    DocType.OTHER: {},
}


class ExtractedField(BaseModel):
    value: str | None
    confidence: float = Field(ge=0, le=1)
    page: int | None = None  # 1-based (DI-5)
    evidence: str | None = None  # the exact text the value was read from (DI-5)
    char_start: int | None = None  # offset of evidence on its page
    char_end: int | None = None


class Classification(BaseModel):
    doc_type: DocType
    confidence: float = Field(ge=0, le=1)


class ValidationIssue(BaseModel):
    rule: str
    field: str | None
    passed: bool
    severity: str = "major"  # critical | major | minor
    message: str


class DocumentAnalysis(BaseModel):
    classification: Classification
    fields: dict[str, ExtractedField]
    validation: list[ValidationIssue]
    method: str  # llm | rules
    warnings: list[str] = Field(default_factory=list)

    def values(self) -> dict[str, Any]:
        return {k: f.value for k, f in self.fields.items() if f.value is not None}
