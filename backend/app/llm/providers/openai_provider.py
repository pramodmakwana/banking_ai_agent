"""OpenAI adapter using the Responses API."""

from __future__ import annotations

import json
import time
from typing import Any

import openai

from app.llm.providers.base import LLMProvider, ProviderError, ProviderRefusal
from app.llm.types import ChatMessage, ChatRequest, ChatResponse, Role, ToolCall, Usage


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(
        self, api_key: str | None, timeout: float = 120.0, embedding_dim: int = 768
    ) -> None:
        self.embedding_dim = embedding_dim
        # Retries are handled once, in LLMClient, so disable SDK-level retries.
        self._client = openai.OpenAI(api_key=api_key, timeout=timeout, max_retries=0)

    def _input(self, messages: list[ChatMessage]) -> tuple[str | None, list[Any]]:
        instructions: list[str] = []
        items: list[Any] = []
        for msg in messages:
            if msg.role == Role.SYSTEM:
                instructions.append(msg.content)
            elif msg.role == Role.USER:
                if msg.images:
                    parts: list[dict[str, Any]] = [
                        {
                            "type": "input_image",
                            "image_url": f"data:{i.media_type};base64,{i.data_b64}",
                        }
                        for i in msg.images
                    ]
                    parts.append({"type": "input_text", "text": msg.content})
                    items.append({"role": "user", "content": parts})
                else:
                    items.append({"role": "user", "content": msg.content})
            elif msg.role == Role.ASSISTANT:
                if msg.provider_raw_source == self.name and msg.provider_raw is not None:
                    # Replay output items (reasoning + function calls) unchanged.
                    items.extend(msg.provider_raw)
                    continue
                if msg.content:
                    items.append({"role": "assistant", "content": msg.content})
                for call in msg.tool_calls:
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": call.id,
                            "name": call.name,
                            "arguments": json.dumps(call.arguments),
                        }
                    )
            elif msg.role == Role.TOOL:
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": msg.tool_call_id,
                        "output": msg.content,
                    }
                )
        return ("\n\n".join(instructions) or None), items

    def chat(self, request: ChatRequest) -> ChatResponse:
        instructions, items = self._input(request.messages)
        kwargs: dict[str, Any] = {
            "model": request.model,
            "input": items,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
        }
        if instructions:
            kwargs["instructions"] = instructions
        if request.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                    "strict": False,
                }
                for t in request.tools
            ]
        if request.response_format:
            kwargs["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": request.response_format.name,
                    "schema": request.response_format.json_schema,
                    "strict": False,
                }
            }

        started = time.perf_counter()
        try:
            resp = self._client.responses.create(**kwargs)
        except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as e:
            raise ProviderError(f"openai call failed: {e}") from e
        latency_ms = (time.perf_counter() - started) * 1000

        text_parts: list[str] = []
        calls: list[ToolCall] = []
        raw_items: list[Any] = []
        for item in resp.output:
            raw_items.append(item.model_dump(exclude_none=True))
            if item.type == "message":
                for part in item.content:
                    if part.type == "output_text":
                        text_parts.append(part.text)
                    elif part.type == "refusal":
                        raise ProviderRefusal(part.refusal)
            elif item.type == "function_call":
                calls.append(
                    ToolCall(
                        id=item.call_id,
                        name=item.name,
                        arguments=json.loads(item.arguments or "{}"),
                    )
                )

        usage = Usage()
        if resp.usage is not None:
            details = getattr(resp.usage, "input_tokens_details", None)
            usage = Usage(
                input_tokens=resp.usage.input_tokens,
                output_tokens=resp.usage.output_tokens,
                cached_input_tokens=getattr(details, "cached_tokens", 0) or 0,
            )
        text = "".join(text_parts)
        return ChatResponse(
            provider=self.name,
            model=request.model,
            text=text,
            tool_calls=calls,
            stop_reason="tool_use" if calls else resp.status,
            usage=usage,
            latency_ms=latency_ms,
            assistant_message=ChatMessage(
                role=Role.ASSISTANT,
                content=text,
                tool_calls=calls,
                provider_raw=raw_items,
                provider_raw_source=self.name,
            ),
        )

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        try:
            # Ask for the same size as the local model so one pgvector column fits both.
            resp = self._client.embeddings.create(
                model=model, input=texts, dimensions=self.embedding_dim
            )
        except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as e:
            raise ProviderError(f"openai embed failed: {e}") from e
        return [d.embedding for d in resp.data]
