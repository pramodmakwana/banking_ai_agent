"""Describes the five agents and the supervisor, for the UI and the docs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.agent.agents import AGENTS
from app.agent.graph import NODES

router = APIRouter(prefix="/api/v1/agents", tags=["agent"])


@router.get("")
def list_agents() -> dict[str, Any]:
    return {
        "nodes": NODES,
        "agents": [
            {
                "key": a.key,
                "name": a.name,
                "nodes": list(a.nodes),
                "responsibility": a.responsibility,
                "skills": a.skills,
            }
            for a in AGENTS
        ],
    }
