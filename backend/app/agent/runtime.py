"""What every agent may use. The supervisor (graph.Investigator) implements it.

Agents never call each other. Each reads the shared InvestigationState and returns
an update; the supervisor decides who runs next.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.agent.state import InvestigationState
from app.db.models import Case
from app.llm.client import LLMClient
from app.rag.search import PolicySearch
from app.security.pii import PiiVault
from app.tools.executor import ToolExecutor


class AgentLimitExceeded(RuntimeError):
    pass


class Runtime(Protocol):
    db: Session
    llm: LLMClient
    executor: ToolExecutor
    search: PolicySearch

    @property
    def case(self) -> Case: ...

    @property
    def run_id(self) -> uuid.UUID: ...

    def vault(self, state: InvestigationState) -> PiiVault: ...

    def tool(
        self,
        state: InvestigationState,
        name: str,
        args: dict[str, Any],
        rationale: str | None = None,
    ) -> dict[str, Any]: ...


def as_json(obj: Any) -> str:
    return json.dumps(obj, indent=1, default=str, ensure_ascii=False)
