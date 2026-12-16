from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import CurrentUser
from app.audit import service as audit
from app.core.security import create_token, verify_password
from app.db.models import ActorType, User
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


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, db: DbSession) -> LoginOut:
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong email or password")
    audit.record(db, event_type="user.login", actor_type=ActorType.USER, actor_id=str(user.id))
    db.commit()
    return LoginOut(
        token=create_token({"sub": str(user.id), "role": user.role}), user=user_out(user)
    )


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return user_out(user)
