from __future__ import annotations

import pytest
from pydantic import BaseModel

from app.core.config import Settings, Stage
from app.llm.cache import CacheMiss, CacheMode, ResponseCache
from app.llm.client import LLMClient, StructuredOutputError
from app.llm.providers.fake import FakeProvider
from app.llm.types import ChatMessage, ChatRequest, ChatResponse, ToolCall, ToolSpec, Usage
from app.llm.usage import BudgetExceeded, UsageTracker, current_tracker
from app.security.pii import PiiKind, PiiVault


def _client(
    settings: Settings, provider: FakeProvider, cache: ResponseCache | None = None
) -> LLMClient:
    return LLMClient(
        settings,
        providers={provider.name: provider},
        cache=cache,
        stage_targets={s: (provider.name, "m") for s in Stage},
    )


def test_external_provider_never_sees_pii_and_tool_args_are_restored(settings: Settings) -> None:
    def handler(req: ChatRequest) -> ChatResponse:
        prompt = req.messages[-1].content
        token = prompt.split()[-1]
        return ChatResponse(
            provider="ext",
            model=req.model,
            text=f"Customer {token} looks fine",
            tool_calls=[ToolCall(id="1", name="crm_get_customer", arguments={"name": token})],
        )

    provider = FakeProvider(name="ext", handler=handler, external=True)
    vault = PiiVault()
    vault.register("Priya Castellanos", PiiKind.NAME)
    resp = _client(settings, provider).chat(
        Stage.ASSESS, [ChatMessage.user("Check Priya Castellanos")], vault=vault
    )
    sent = provider.requests[0].messages[-1].content
    assert "Priya" not in sent and "[[PII:NAME:1]]" in sent
    assert resp.text == "Customer Priya Castellanos looks fine"
    assert resp.tool_calls[0].arguments == {"name": "Priya Castellanos"}
    # History stays redacted for the next provider call.
    assert "Priya" not in resp.to_assistant_message().content


def test_local_provider_skips_redaction_by_default(settings: Settings) -> None:
    provider = FakeProvider(name="local", external=False)
    vault = PiiVault()
    vault.register("Priya Castellanos", PiiKind.NAME)
    _client(settings, provider).chat(
        Stage.ASSESS, [ChatMessage.user("Priya Castellanos")], vault=vault
    )
    assert provider.requests[0].messages[0].content == "Priya Castellanos"


def test_cache_serves_repeat_calls_and_replay_mode_fails_on_miss(
    settings: Settings, tmp_path
) -> None:
    provider = FakeProvider(
        responses=[ChatResponse(provider="fake", model="m", text="hi", usage=Usage(input_tokens=3))]
    )
    cache = ResponseCache(tmp_path, CacheMode.READ_WRITE)
    client = _client(settings, provider, cache)
    msgs = [ChatMessage.user("hello")]
    first = client.chat(Stage.DEFAULT, msgs)
    second = client.chat(Stage.DEFAULT, msgs)
    assert len(provider.requests) == 1
    assert not first.cached and second.cached and second.text == "hi"

    replay = _client(settings, provider, ResponseCache(tmp_path, CacheMode.REPLAY))
    assert replay.chat(Stage.DEFAULT, msgs).text == "hi"
    with pytest.raises(CacheMiss):
        replay.chat(Stage.DEFAULT, [ChatMessage.user("something new")])


def test_budget_stops_the_run(settings: Settings) -> None:
    provider = FakeProvider(
        handler=lambda r: ChatResponse(provider="fake", model="m", text="x", usage=Usage())
    )
    client = _client(settings, provider)
    tracker = UsageTracker(budget_usd=0.01)
    token = current_tracker.set(tracker)
    try:
        client.chat(Stage.DEFAULT, [ChatMessage.user("a")])
        tracker.calls[0].cost_usd = 0.02  # pretend the first call was expensive
        with pytest.raises(BudgetExceeded):
            client.chat(Stage.DEFAULT, [ChatMessage.user("b")])
    finally:
        current_tracker.reset(token)
    assert tracker.by_stage()["default"]["calls"] == 1


class Verdict(BaseModel):
    decision: str
    confidence: float


def test_structured_output_repairs_once(settings: Settings) -> None:
    provider = FakeProvider(
        responses=[
            ChatResponse(provider="fake", model="m", text='{"decision": "approve"}'),
            ChatResponse(
                provider="fake",
                model="m",
                text='```json\n{"decision": "hold", "confidence": 0.8}\n```',
            ),
        ]
    )
    result = _client(settings, provider).structured(Stage.ASSESS, [ChatMessage.user("go")], Verdict)
    assert result == Verdict(decision="hold", confidence=0.8)
    repair_prompt = provider.requests[1].messages[-1].content
    assert "did not match" in repair_prompt


def test_structured_output_gives_up_after_one_repair(settings: Settings) -> None:
    provider = FakeProvider(handler=lambda r: ChatResponse(provider="fake", model="m", text="nope"))
    with pytest.raises(StructuredOutputError):
        _client(settings, provider).structured(Stage.ASSESS, [ChatMessage.user("go")], Verdict)
    assert len(provider.requests) == 2


def test_tool_specs_reach_the_provider(settings: Settings) -> None:
    provider = FakeProvider()
    tool = ToolSpec(
        name="crm_get_customer",
        description="Read a CRM record",
        parameters={"type": "object", "properties": {"customer_id": {"type": "string"}}},
    )
    _client(settings, provider).chat(Stage.ASSESS, [ChatMessage.user("x")], tools=[tool])
    assert provider.requests[0].tools[0].name == "crm_get_customer"
