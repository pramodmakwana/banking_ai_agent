from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.models import Case, UserRole


class ActorKind(StrEnum):
    AGENT = "agent"
    USER = "user"


@dataclass(frozen=True)
class Actor:
    kind: ActorKind
    id: str
    role: str  # "agent" or a UserRole value

    @classmethod
    def agent(cls, run_id: uuid.UUID | None = None) -> Actor:
        return cls(ActorKind.AGENT, f"agent:{run_id}" if run_id else "agent", "agent")

    @classmethod
    def user(cls, user_id: str, role: UserRole | str) -> Actor:
        return cls(ActorKind.USER, user_id, str(role))


class ToolError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


@dataclass
class ToolContext:
    db: Session
    http: httpx.Client
    case: Case | None
    actor: Actor
    run_id: uuid.UUID | None = None
    idempotency_key: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[ToolContext, Any], dict[str, Any]]


@dataclass(frozen=True)
class Tool:
    name: str  # dotted, e.g. "crm.get_customer"
    description: str
    input_model: type[BaseModel]
    kind: Literal["read", "write"]
    handler: Handler
    risk: Literal["low", "medium", "high"] = "low"
    # Roles that may execute this tool directly. The agent never executes writes.
    execute_roles: frozenset[str] = frozenset({"agent", "analyst", "compliance"})

    @property
    def llm_name(self) -> str:
        """Function-calling APIs only allow [a-zA-Z0-9_-]."""
        return self.name.replace(".", "__")

    def json_schema(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        return schema


def canonical_args(args: dict[str, Any]) -> str:
    return json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)


def proposal_key(case_id: uuid.UUID | None, tool: str, args: dict[str, Any]) -> str:
    """Same case, tool and arguments -> same key, so retries never duplicate (AX-5)."""
    raw = f"{case_id}|{tool}|{canonical_args(args)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:40]
