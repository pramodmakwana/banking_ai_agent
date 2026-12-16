"""PII redaction and tokenisation (SEC-1, SEC-2).

Two tools:

* ``PiiVault`` - reversible, per-case tokenisation. Known values from the case
  (names, dates of birth, document numbers, addresses) and pattern matches are
  swapped for stable placeholders such as ``[[PII:NAME:1]]`` before text goes to
  an external model, and restored only for the reviewer UI.
* ``scrub_text`` - irreversible scrubbing used by the log formatter, audit log
  and evaluation outputs. It removes pattern matches plus every value that any
  vault has registered in this process.

Names cannot be found reliably with regular expressions, so they are redacted
by value: the case record tells us exactly which names, dates and numbers are
sensitive, and those are registered with the vault up front.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from enum import StrEnum


class PiiKind(StrEnum):
    NAME = "NAME"
    DOB = "DOB"
    DOC_NUMBER = "DOCNUM"
    ACCOUNT = "ACCOUNT"
    ADDRESS = "ADDRESS"
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    DATE = "DATE"
    OTHER = "OTHER"


# Ordered: more specific patterns first.
_PATTERNS: list[tuple[PiiKind, re.Pattern[str]]] = [
    (PiiKind.EMAIL, re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    # IBAN-like and long account numbers
    (PiiKind.ACCOUNT, re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
    (PiiKind.ACCOUNT, re.compile(r"\b\d{8,18}\b")),
    (PiiKind.PHONE, re.compile(r"(?<!\w)\+\d[\d\s-]{7,14}\d\b")),
    # Passport / licence style: 1-2 letters followed by 6-9 digits
    (PiiKind.DOC_NUMBER, re.compile(r"\b[A-Z]{1,2}\d{6,9}\b")),
]

_TOKEN_RE = re.compile(r"\[\[PII:[A-Z]+:\d+\]\]")

_registry_lock = threading.Lock()
_registered_values: set[str] = set()


def _register_global(value: str) -> None:
    if len(value) >= 3:
        with _registry_lock:
            _registered_values.add(value)


def scrub_text(text: str) -> str:
    """Irreversibly remove known PII values and PII-shaped patterns from text."""
    if not text:
        return text
    with _registry_lock:
        values = sorted(_registered_values, key=len, reverse=True)
    for value in values:
        if value in text:
            text = text.replace(value, "[REDACTED]")
    for kind, pattern in _PATTERNS:
        text = pattern.sub(f"[REDACTED:{kind.value}]", text)
    return text


@dataclass
class PiiVault:
    """Reversible tokenisation for one case."""

    _by_value: dict[str, str] = field(default_factory=dict)
    _by_token: dict[str, str] = field(default_factory=dict)
    _counters: dict[PiiKind, int] = field(default_factory=dict)

    def register(self, value: str | None, kind: PiiKind = PiiKind.OTHER) -> str | None:
        """Register a known sensitive value and return its token."""
        if not value or not value.strip():
            return None
        value = value.strip()
        if value in self._by_value:
            return self._by_value[value]
        self._counters[kind] = self._counters.get(kind, 0) + 1
        token = f"[[PII:{kind.value}:{self._counters[kind]}]]"
        self._by_value[value] = token
        self._by_token[token] = value
        _register_global(value)
        return token

    def register_many(self, values: dict[str, PiiKind]) -> None:
        for value, kind in values.items():
            self.register(value, kind)

    def redact(self, text: str) -> str:
        """Replace registered values and pattern matches with reversible tokens."""
        if not text:
            return text
        for value in sorted(self._by_value, key=len, reverse=True):
            text = text.replace(value, self._by_value[value])
        for kind, pattern in _PATTERNS:

            def _swap(match: re.Match[str], kind: PiiKind = kind) -> str:
                token = self.register(match.group(0), kind)
                return token or match.group(0)

            # Don't re-tokenise inside existing tokens.
            parts = _TOKEN_RE.split(text)
            tokens = _TOKEN_RE.findall(text)
            rebuilt = [pattern.sub(_swap, part) for part in parts]
            text = "".join(
                piece + (tokens[i] if i < len(tokens) else "") for i, piece in enumerate(rebuilt)
            )
        return text

    def restore(self, text: str) -> str:
        """Put original values back (reviewer UI only)."""
        return _TOKEN_RE.sub(lambda m: self._by_token.get(m.group(0), m.group(0)), text)

    @property
    def size(self) -> int:
        return len(self._by_value)
