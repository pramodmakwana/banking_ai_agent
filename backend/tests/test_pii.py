import io
import json
import logging

from app.core.logging import JsonFormatter
from app.security.pii import PiiKind, PiiVault, scrub_text


def test_redact_and_restore_round_trip() -> None:
    vault = PiiVault()
    vault.register_many({"Amelia Hartwell": PiiKind.NAME, "1988-04-12": PiiKind.DOB})
    text = "Applicant Amelia Hartwell, born 1988-04-12, passport GB1234567, mail a.h@example.com"
    redacted = vault.redact(text)
    for secret in ("Amelia Hartwell", "1988-04-12", "GB1234567", "a.h@example.com"):
        assert secret not in redacted
    assert "[[PII:NAME:1]]" in redacted
    assert vault.restore(redacted) == text


def test_redact_is_stable_for_repeated_values() -> None:
    vault = PiiVault()
    a = vault.redact("passport GB7654321")
    b = vault.redact("again GB7654321")
    assert a.split()[-1] == b.split()[-1]


def test_scrub_removes_registered_values_and_patterns() -> None:
    PiiVault().register("Tobias Wrenfield", PiiKind.NAME)
    out = scrub_text("Tobias Wrenfield account 12345678901 phone +44 7700 900123")
    assert "Tobias" not in out
    assert "12345678901" not in out
    assert "7700" not in out


def test_log_lines_never_carry_known_pii() -> None:
    """SEC-2: a known synthetic PII value must not appear in any log output."""
    PiiVault().register("Margot Ellison-Vale", PiiKind.NAME)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("pii-test")
    logger.addHandler(handler)
    logger.propagate = False
    logger.warning("payload", extra={"customer": {"name": "Margot Ellison-Vale"}})
    line = stream.getvalue()
    assert "Margot" not in line
    json.loads(line)  # still valid JSON
