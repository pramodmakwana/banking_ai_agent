"""Request dependencies: the signed-in user and role checks (SEC-4, SEC-5)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from app.core.security import InvalidToken, decode_token
from app.db.models import User, UserRole
from app.db.session import DbSession


def current_user(db: DbSession, authorization: Annotated[str | None, Header()] = None) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in required")
    try:
        claims = decode_token(authorization.split(" ", 1)[1].strip())
    except InvalidToken as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    # Tokens for one document or for the MCP server are signed with the same secret.
    if "sub" not in claims or "aud" in claims:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not a session token")
    user = db.get(User, uuid.UUID(claims["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "user not found or inactive")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    allowed = {r.value for r in roles}

    def check(user: CurrentUser) -> User:
        if user.role not in allowed and user.role != UserRole.ADMIN.value:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"needs role: {', '.join(sorted(allowed))}"
            )
        return user

    return check


Reviewer = Annotated[User, Depends(require_roles(UserRole.ANALYST, UserRole.COMPLIANCE))]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
