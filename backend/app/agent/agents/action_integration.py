"""Action & Integration agent: drafts the actions that carry out the decision (AX-*).

Drafts stay in the shared state so the critic can check them. Only after the critic
passes does the supervisor register them as proposals, and only a human approval
executes one (through REST or MCP, with an idempotency key).
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.agent import policy, prompts
from app.agent.runtime import Runtime, as_json
from app.agent.state import InvestigationState, ProposedStep, Recommendation
from app.core.config import Stage
from app.llm.types import ChatMessage, ToolSpec
from app.tools.registry import TOOLS

READ_TOOLS_FOR_PLANNING = {
    "crm.get_customer",
    "core_banking.get_customer_status",
    "sanctions.screen",
}


def draft_actions(rt: Runtime, state: InvestigationState) -> dict[str, Any]:
    rec = state.recommendation
    assert rec is not None
    steps: list[ProposedStep] = []
    guardrails = list(rec.guardrails_applied)
    if state.config.propose_method == "llm":
        steps = _draft_with_model(rt, state, rec)
        if not steps:
            guardrails.append("model drafted no actions; used template actions")
    if not steps:
        steps = policy.template_actions(
            rec.decision, rec.discrepancies, state.customer_ref, rec.summary
        )
    rec = rec.model_copy(update={"proposed_actions": steps, "guardrails_applied": guardrails})
    return {"recommendation": rec, "tool_calls": state.tool_calls}


def register(rt: Runtime, state: InvestigationState) -> Recommendation:
    """Turn checked drafts into proposals awaiting human approval (AX-3)."""
    rec = state.recommendation
    assert rec is not None
    steps = []
    for step in rec.proposed_actions:
        res = rt.tool(state, step.tool, step.arguments, step.rationale)
        action_id = res.get("proposed_action_id")
        steps.append(step.model_copy(update={"action_id": str(action_id) if action_id else None}))
    return rec.model_copy(update={"proposed_actions": steps})


def _draft_with_model(
    rt: Runtime, state: InvestigationState, rec: Recommendation
) -> list[ProposedStep]:
    tools = [
        ToolSpec(
            name=t.llm_name, description=t.description, parameters=t.json_schema(), kind=t.kind
        )
        for t in TOOLS.values()
        if t.kind == "write" or t.name in READ_TOOLS_FOR_PLANNING
    ]
    history = [
        ChatMessage.system(prompts.PROPOSE_SYSTEM),
        ChatMessage.user(
            prompts.PROPOSE_USER.format(
                decision=rec.decision.value,
                risk=rec.risk_rating,
                customer_id=state.customer_ref,
                summary=rec.summary,
                discrepancies=as_json(
                    [
                        {"field": d.field, "severity": d.severity, "explanation": d.explanation}
                        for d in rec.discrepancies
                    ]
                ),
                citations=", ".join(c.citation for c in rec.citations),
            )
        ),
    ]
    if state.critique and state.critique.verdict == "revise":
        history[-1] = ChatMessage.user(
            history[-1].content
            + prompts.CRITIC_FEEDBACK.format(
                issues="\n".join(
                    f"- {i.message}" for i in state.critique.issues if i.check == "actions"
                )
                or "- (no action problems)"
            )
        )
    steps: list[ProposedStep] = []
    vault = rt.vault(state)
    for _ in range(6):  # model turns
        resp = rt.llm.chat(Stage.PROPOSE, history, tools=tools, max_output_tokens=3000, vault=vault)
        if not resp.tool_calls:
            break
        history.append(resp.to_assistant_message())
        for call in resp.tool_calls:
            tool = TOOLS.get(call.name.replace("__", "."))
            if tool is None:
                result: dict[str, Any] = {"status": "error", "error": f"unknown tool {call.name}"}
            elif tool.kind == "write":
                try:
                    args = tool.input_model.model_validate(call.arguments).model_dump(
                        mode="json", exclude_none=True
                    )
                    steps.append(
                        ProposedStep(tool=tool.name, arguments=args, rationale=resp.text or "")
                    )
                    result = {
                        "status": "drafted",
                        "note": "a human must approve this before it runs",
                    }
                except ValidationError as exc:
                    result = {"status": "invalid", "error": str(exc)[:1000]}
            else:
                result = rt.tool(state, tool.name, call.arguments)
            history.append(
                ChatMessage.tool_result(
                    call,
                    json.dumps(
                        {k: result.get(k) for k in ("status", "output", "error", "note")},
                        default=str,
                    )[:4000],
                )
            )
    return steps
