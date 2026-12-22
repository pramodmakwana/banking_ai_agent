"""Builds an Investigator for API requests from settings plus per-run overrides."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.agent.graph import Investigator
from app.agent.state import AgentConfig
from app.core.config import get_settings
from app.llm import get_llm_client
from app.rag.search import build_search
from app.tools.executor import ToolExecutor

# What a reviewer may change on a run. Everything else (screening, confidence floor, step,
# tool and critic limits) is a control, not a preference, and comes from settings (TM-03).
REVIEWER_OVERRIDES = frozenset(
    {
        "extraction_method",
        "assess_method",
        "propose_method",
        "analytics_method",
        "critic_method",
        "rag_use_vector",
        "rag_k",
        "rag_min_similarity",
        "targets",
    }
)


def reviewer_config(overrides: dict[str, Any], base: dict[str, Any] | None = None) -> AgentConfig:
    """Config for a run started over the API. ``base`` is the stored config of a run being
    replayed; its control settings are ignored too, so an old run cannot weaken a new one."""
    blocked = sorted(set(overrides) - REVIEWER_OVERRIDES)
    if blocked:
        raise ValueError(f"these run settings cannot be changed here: {', '.join(blocked)}")
    kept = {k: v for k, v in (base or {}).items() if k in REVIEWER_OVERRIDES}
    config = default_agent_config({**kept, **overrides})
    return AgentConfig.model_validate(config.model_dump(warnings=False))


def default_agent_config(overrides: dict[str, Any] | None = None) -> AgentConfig:
    s = get_settings()
    base = AgentConfig(
        extraction_method=s.agent_mode,
        assess_method=s.agent_mode,
        propose_method=s.agent_mode,
        rag_use_vector=s.rag_use_vector,
        rag_k=s.rag_top_k,
        rag_min_similarity=s.rag_min_similarity,
        min_confidence=s.agent_min_confidence,
        max_steps=s.agent_max_steps,
        max_tool_calls=s.agent_max_tool_calls,
    )
    return base.model_copy(update=overrides or {})


def build_investigator(
    db: Session, config: AgentConfig | None = None, executor: ToolExecutor | None = None
) -> Investigator:
    llm = get_llm_client()
    cfg = config or default_agent_config()
    if cfg.targets:
        from app.core.config import ProviderName, Stage

        s = get_settings()
        targets = {}
        for stage, target in cfg.targets.items():
            provider, _, model = target.partition(":")
            targets[Stage(stage)] = (provider, model or s.default_model_for(ProviderName(provider)))
        llm = llm.with_targets(targets)
    return Investigator(db, llm, executor or ToolExecutor(db), cfg, search=build_search(db, llm))
