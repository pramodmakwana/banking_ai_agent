"""Adapter translation tests. No network: HTTP is mocked or only payloads are built."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.core.config import Settings, Stage
from app.llm.client import LLMClient
from app.llm.pricing import cost_usd
from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.base import ProviderTimeout
from app.llm.providers.ollama import OllamaProvider
from app.llm.providers.openai_provider import OpenAIProvider
from app.llm.types import ChatMessage, ChatRequest, Role, ToolCall, ToolSpec

TOOL = ToolSpec(
    name="crm_get_customer",
    description="Read a CRM record",
    parameters={"type": "object", "properties": {"customer_id": {"type": "string"}}},
)

HISTORY = [
    ChatMessage.system("You are an onboarding investigator."),
    ChatMessage.user("Check customer C-1"),
    ChatMessage(
        role=Role.ASSISTANT,
        content="",
        tool_calls=[ToolCall(id="t1", name="crm_get_customer", arguments={"customer_id": "C-1"})],
    ),
    ChatMessage(
        role=Role.TOOL, content='{"name": "X"}', tool_call_id="t1", name="crm_get_customer"
    ),
]


@respx.mock
def test_ollama_parses_tool_calls_and_usage() -> None:
    respx.post("http://ollama:11434/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "crm_get_customer",
                                "arguments": {"customer_id": "C-1"},
                            }
                        }
                    ],
                },
                "done_reason": "stop",
                "prompt_eval_count": 42,
                "eval_count": 7,
            },
        )
    )
    provider = OllamaProvider("http://ollama:11434")
    resp = provider.chat(ChatRequest(model="qwen2.5:7b", messages=HISTORY[:2], tools=[TOOL]))
    assert resp.tool_calls[0].name == "crm_get_customer"
    assert resp.tool_calls[0].arguments == {"customer_id": "C-1"}
    assert resp.usage.input_tokens == 42 and resp.usage.output_tokens == 7
    sent = respx.calls.last.request.content
    assert b'"tools"' in sent and b'"stream":false' in sent


def test_anthropic_groups_tool_results_and_extracts_system() -> None:
    provider = AnthropicProvider(api_key="test")
    system, messages = provider._messages(HISTORY)
    assert system == "You are an onboarding investigator."
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"][0]["type"] == "tool_use"
    assert messages[2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": '{"name": "X"}',
    }


def test_anthropic_replays_native_blocks_unchanged() -> None:
    raw = [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "ok"}]
    msg = ChatMessage(
        role=Role.ASSISTANT, content="ok", provider_raw=raw, provider_raw_source="anthropic"
    )
    _, messages = AnthropicProvider(api_key="test")._messages([ChatMessage.user("hi"), msg])
    assert messages[1]["content"] == raw


def test_openai_builds_function_call_items() -> None:
    instructions, items = OpenAIProvider(api_key="test")._input(HISTORY)
    assert instructions == "You are an onboarding investigator."
    assert items[1]["type"] == "function_call" and items[1]["call_id"] == "t1"
    assert items[2] == {"type": "function_call_output", "call_id": "t1", "output": '{"name": "X"}'}


def test_pricing() -> None:
    assert cost_usd("ollama", "anything", 10_000, 10_000) == 0.0
    assert cost_usd("anthropic", "claude-opus-5-5", 1_000_000, 1_000_000) == 24.0
    assert cost_usd("openai", "unpriced-model", 10, 10) is None


@respx.mock
def test_ollama_time_limit_is_not_retried(settings: Settings) -> None:
    """NF-11: the same request on the same machine would only time out again."""
    route = respx.post("http://ollama:11434/api/chat").mock(side_effect=httpx.ReadTimeout("slow"))
    client = LLMClient(
        settings,
        providers={"ollama": OllamaProvider("http://ollama:11434")},
        stage_targets={s: ("ollama", "m") for s in Stage},
    )
    with pytest.raises(ProviderTimeout, match="LLM_TIMEOUT_SECONDS"):
        client.chat(Stage.DEFAULT, [ChatMessage.user("hi")])
    assert route.call_count == 1
