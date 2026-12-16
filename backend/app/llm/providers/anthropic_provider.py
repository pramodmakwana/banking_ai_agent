"""Anthropic Claude adapter (Messages API).

Claude is the comparison model in the Evaluation Studio. Notes on the current API:
thinking is adaptive (depth set with ``output_config.effort``), forced
``tool_choice`` is not used, and refusals are rescued server-side with
``fallbacks: "default"`` when enabled.
"""

from __future__ import annotations

import time
from typing import Any

import anthropic

from app.llm.providers.base import LLMProvider, ProviderError, ProviderRefusal
from app.llm.types import ChatMessage, ChatRequest, ChatResponse, Role, ToolCall, Usage

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(
        self,
        api_key: str | None,
        timeout: float = 120.0,
        effort: str = "medium",
        refusal_fallbacks: bool = True,
    ) -> None:
        # Retries are handled once, in LLMClient.
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=0)
        self._effort = effort
        self._fallbacks = refusal_fallbacks

    def _messages(self, messages: list[ChatMessage]) -> tuple[str | None, list[dict[str, Any]]]:
        system: list[str] = []
        out: list[dict[str, Any]] = []
        pending_results: list[dict[str, Any]] = []

        def flush_results() -> None:
            if pending_results:
                # All tool results for one assistant turn go in a single user message.
                out.append({"role": "user", "content": list(pending_results)})
                pending_results.clear()

        for msg in messages:
            if msg.role == Role.SYSTEM:
                system.append(msg.content)
                continue
            if msg.role == Role.TOOL:
                pending_results.append(
                    {"type": "tool_result", "tool_use_id": msg.tool_call_id, "content": msg.content}
                )
                continue
            flush_results()
            if msg.role == Role.USER:
                if msg.images:
                    blocks_in: list[dict[str, Any]] = [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": i.media_type,
                                "data": i.data_b64,
                            },
                        }
                        for i in msg.images
                    ]
                    blocks_in.append({"type": "text", "text": msg.content})
                    out.append({"role": "user", "content": blocks_in})
                else:
                    out.append({"role": "user", "content": msg.content})
            elif msg.role == Role.ASSISTANT:
                if msg.provider_raw_source == self.name and msg.provider_raw is not None:
                    # Replay content blocks (including thinking) unchanged.
                    out.append({"role": "assistant", "content": msg.provider_raw})
                    continue
                blocks: list[dict[str, Any]] = []
                if msg.content:
                    blocks.append({"type": "text", "text": msg.content})
                blocks.extend(
                    {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                    for c in msg.tool_calls
                )
                out.append({"role": "assistant", "content": blocks or msg.content})
        flush_results()
        return ("\n\n".join(system) or None), out

    def chat(self, request: ChatRequest) -> ChatResponse:
        system, messages = self._messages(request.messages)
        output_config: dict[str, Any] = {"effort": self._effort}
        if request.response_format:
            output_config["format"] = {
                "type": "json_schema",
                "schema": request.response_format.json_schema,
            }
        kwargs: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_output_tokens,
            "messages": messages,
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
        }
        if system:
            kwargs["system"] = system
        if request.tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in request.tools
            ]
        if self._fallbacks:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        started = time.perf_counter()
        try:
            resp = self._client.beta.messages.create(**kwargs)
        except (
            anthropic.APIConnectionError,
            anthropic.RateLimitError,
            anthropic.InternalServerError,
        ) as e:
            raise ProviderError(f"anthropic call failed: {e}") from e
        latency_ms = (time.perf_counter() - started) * 1000

        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise ProviderRefusal(f"claude declined: {getattr(details, 'category', None)}")

        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for block in resp.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input)))

        text = "".join(text_parts)
        raw_blocks = [b.model_dump(exclude_none=True) for b in resp.content]
        return ChatResponse(
            provider=self.name,
            model=resp.model,
            text=text,
            tool_calls=calls,
            stop_reason=resp.stop_reason,
            usage=Usage(
                input_tokens=resp.usage.input_tokens,
                output_tokens=resp.usage.output_tokens,
                cached_input_tokens=resp.usage.cache_read_input_tokens or 0,
            ),
            latency_ms=latency_ms,
            assistant_message=ChatMessage(
                role=Role.ASSISTANT,
                content=text,
                tool_calls=calls,
                provider_raw=raw_blocks,
                provider_raw_source=self.name,
            ),
        )
