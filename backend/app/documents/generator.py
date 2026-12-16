"""Render synthetic onboarding documents as PDFs (fixtures for demos and golden cases).

Each document has a text layer so it can be read without OCR. Values are printed as
``Label: value`` lines like many real statements and ID scans after OCR. All people,
addresses and numbers are fictional.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.documents.schemas import DocType
from app.documents.validate import mrz_check_digit

TITLES = {
    DocType.PASSPORT: "REPUBLIC OF FICTLAND - PASSPORT",
    DocType.DRIVING_LICENCE: "FICTLAND DRIVING LICENCE",
    DocType.NATIONAL_ID: "FICTLAND NATIONAL IDENTITY CARD",
    DocType.UTILITY_BILL: "UTILITY BILL",
    DocType.BANK_STATEMENT: "BANK STATEMENT",
    DocType.PAYSLIP: "PAYSLIP",
}

LABELS = {
    "full_name": "Name",
    "date_of_birth": "Date of birth",
    "document_number": "Document number",
    "nationality": "Nationality",
    "issue_date": "Date of issue",
    "expiry_date": "Date of expiry",
    "issuer": "Issuing authority",
    "address": "Address",
    "provider": "Provider",
    "bill_type": "Service",
    "employer": "Employer",
    "gross_monthly_pay": "Gross pay",
    "annual_salary": "Annual salary",
    "average_monthly_credits": "Average monthly credits",
}


def make_mrz(fields: dict[str, Any]) -> str:
    """ICAO-style two-line MRZ with a valid document-number check digit."""
    surname, _, given = str(fields.get("full_name", "")).upper().rpartition(" ")
    name = f"{given.replace(' ', '<')}<<{surname.replace(' ', '<')}" if surname else given
    line1 = f"P<FCL{name}".ljust(44, "<")[:44]
    number = str(fields.get("document_number", "")).upper().ljust(9, "<")[:9]
    dob = str(fields.get("date_of_birth", "")).replace("-", "")[2:]
    exp = str(fields.get("expiry_date", "")).replace("-", "")[2:]
    c_num, c_dob, c_exp = mrz_check_digit(number), mrz_check_digit(dob), mrz_check_digit(exp)
    line2 = f"{number}{c_num}FCL{dob}{c_dob}M{exp}{c_exp}"
    return f"{line1}\n{line2.ljust(44, '<')}"


def render_pdf(doc_type: DocType, fields: dict[str, Any], extra_text: str | None = None) -> bytes:
    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.setTitle(TITLES.get(doc_type, "DOCUMENT"))
    _, height = A4
    y = height - 72
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(72, y, TITLES.get(doc_type, "DOCUMENT"))
    y -= 36
    pdf.setFont("Helvetica", 11)
    for key, value in fields.items():
        if key == "mrz" or value in (None, ""):
            continue
        pdf.drawString(72, y, f"{LABELS.get(key, key.replace('_', ' ').title())}: {value}")
        y -= 20
    if extra_text:
        y -= 12
        for line in extra_text.splitlines():
            pdf.drawString(72, y, line[:110])
            y -= 16
    if doc_type == DocType.PASSPORT and fields.get("document_number"):
        pdf.setFont("Courier", 10)
        for i, line in enumerate((fields.get("mrz") or make_mrz(fields)).splitlines()):
            pdf.drawString(72, 90 - i * 14, line)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()
