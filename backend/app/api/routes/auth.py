from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import CurrentUser
from app.audit import service as audit
from app.core.config import get_settings
from app.core.security import create_token, verify_password
from app.db.models import ActorType, AuditEvent, User
from app.db.session import DbSession

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str


class LoginOut(BaseModel):
    token: str
    user: UserOut


def user_out(u: User) -> UserOut:
    return UserOut(id=u.id, email=u.email, display_name=u.display_name, role=u.role)


def email_fingerprint(email: str) -> str:
    """Groups failures by account without putting an email address in the audit log (SEC-1).
    Hyphenated so the PII scrubber does not mistake a run of digits for an account number."""
    key = get_settings().auth_secret.encode()
    digest = hmac.new(key, f"login:{email}".encode(), hashlib.sha256).hexdigest()
    return "-".join(digest[i : i + 4] for i in range(0, 32, 4))


def _recent_failures(db: DbSession, account: str) -> int:
    """Failed sign-ins for this account in the window (TM-05)."""
    since = datetime.now(UTC) - timedelta(minutes=get_settings().login_window_minutes)
    stmt = select(func.count()).where(
        AuditEvent.event_type == "user.login_failed",
        AuditEvent.ts >= since,
        AuditEvent.payload["account"].astext == account,
    )
    return db.scalar(stmt) or 0


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, db: DbSession) -> LoginOut:
    email = body.email.strip().lower()
    account = email_fingerprint(email)
    if _recent_failures(db, account) >= get_settings().login_max_failures:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "too many failed sign-ins; try again later"
        )
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        audit.record(
            db,
            event_type="user.login_failed",
            actor_type=ActorType.USER,
            actor_id=str(user.id) if user else None,
            payload={"account": account},
        )
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong email or password")
    audit.record(db, event_type="user.login", actor_type=ActorType.USER, actor_id=str(user.id))
    db.commit()
    return LoginOut(
        token=create_token({"sub": str(user.id), "role": user.role}), user=user_out(user)
    )


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return user_out(user)
