"""Password hashing and signed session tokens (SEC-5), standard library only.

Tokens are ``base64url(payload).base64url(hmac_sha256(payload))``, with an expiry.
That is all this app needs; a deployment behind a corporate identity provider would
swap this module for OIDC.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from app.core.config import get_settings

_ITERATIONS = 240_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), int(iterations)
    )
    return hmac.compare_digest(candidate.hex(), digest)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _sign(body: str, secret: str) -> str:
    return _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())


def create_token(claims: dict[str, Any], *, ttl_minutes: int | None = None) -> str:
    s = get_settings()
    ttl = ttl_minutes if ttl_minutes is not None else s.auth_token_ttl_minutes
    payload = {**claims, "exp": int(time.time()) + ttl * 60}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{_sign(body, s.auth_secret)}"


class InvalidToken(ValueError):
    pass


def decode_token(token: str) -> dict[str, Any]:
    try:
        body, sig = token.split(".")
    except ValueError as exc:
        raise InvalidToken("malformed token") from exc
    if not hmac.compare_digest(sig, _sign(body, get_settings().auth_secret)):
        raise InvalidToken("bad signature")
    payload: dict[str, Any] = json.loads(_unb64(body))
    if payload.get("exp", 0) < time.time():
        raise InvalidToken("token expired")
    return payload


def service_token(service: str) -> str:
    """Credential for calls between our own services, derived from ``AUTH_SECRET`` so the
    API and the worker agree on it without another secret to manage (TM-01)."""
    return _sign(f"service:{service}", get_settings().auth_secret)


def check_service_token(service: str, token: str | None) -> bool:
    return hmac.compare_digest((token or "").encode(), service_token(service).encode())
