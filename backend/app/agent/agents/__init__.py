"""The five agents and the graph nodes each one owns.

The supervisor in ``app.agent.graph`` is deterministic: it routes between these
agents over a shared state, pauses for human review, and loops back from the
critic to investigation a bounded number of times.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    key: str
    name: str
    nodes: tuple[str, ...]
    responsibility: str
    skills: str


AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        "supervisor",
        "Supervisor",
        ("intake", "await_review", "execute", "close", "fail_safe"),
        "Loads the case, routes between agents, pauses for human review, fails safe to a human.",
        "Deterministic LangGraph orchestration, checkpoints, replay",
    ),
    AgentSpec(
        "document_intelligence",
        "Document Intelligence",
        ("extract",),
        "Classifies and extracts IDs, bills and statements, then validates them.",
        "Vision models, OCR fallback, structured outputs",
    ),
    AgentSpec(
        "investigation",
        "Investigation & Analytics",
        ("cross_check", "analytics", "assess"),
        "Compares sources, queries case history with read-only SQL, and judges the case.",
        "Text-to-SQL with guardrails, tool calling, reasoning",
    ),
    AgentSpec(
        "policy_rag",
        "Policy & RAG",
        ("retrieve_policy",),
        "Finds the policy sections that govern each finding, with citations.",
        "Hybrid search, embeddings, reranking",
    ),
    AgentSpec(
        "action",
        "Action & Integration",
        ("propose_actions",),
        "Drafts CRM updates, document requests, emails, tickets and notes. Runs only what a human approved.",
        "MCP and REST tools, idempotency, enterprise integration",
    ),
    AgentSpec(
        "critic",
        "Evaluator & Critic",
        ("critic",),
        "Checks evidence, citations, numbers and actions before a human sees them.",
        "Groundedness checks, hallucination detection, LLM-as-judge",
    ),
)

NODE_TO_AGENT: dict[str, str] = {n: a.key for a in AGENTS for n in a.nodes}
