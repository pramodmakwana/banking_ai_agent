"""Ollama adapter: free local models for development and CI plumbing tests."""

from __future__ import annotations

import time
import uuid
from typing import Any

import httpx

from app.llm.providers.base import LLMProvider, ProviderError, ProviderTimeout
from app.llm.types import ChatMessage, ChatRequest, ChatResponse, Role, ToolCall, Usage


class OllamaProvider(LLMProvider):
    name = "ollama"
    external = False

    def __init__(self, base_url: str, timeout: float = 120.0) -> None:
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    @staticmethod
    def _message(msg: ChatMessage) -> dict[str, Any]:
        out: dict[str, Any] = {"role": msg.role.value, "content": msg.content}
        if msg.images:
            out["images"] = [i.data_b64 for i in msg.images]
        if msg.role == Role.ASSISTANT and msg.tool_calls:
            out["tool_calls"] = [
                {"function": {"name": c.name, "arguments": c.arguments}} for c in msg.tool_calls
            ]
        if msg.role == Role.TOOL and msg.name:
            out["tool_name"] = msg.name
        return out

    def chat(self, request: ChatRequest) -> ChatResponse:
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [self._message(m) for m in request.messages],
            "stream": False,
            "options": {"num_predict": request.max_output_tokens, "temperature": 0},
        }
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in request.tools
            ]
        if request.response_format:
            body["format"] = request.response_format.json_schema

        started = time.perf_counter()
        try:
            resp = self._http.post("/api/chat", json=body)
            resp.raise_for_status()
        except httpx.ReadTimeout as exc:
            raise ProviderTimeout(
                "ollama did not finish in time; raise LLM_TIMEOUT_SECONDS or use a smaller model"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"ollama chat failed: {exc}") from exc
        latency_ms = (time.perf_counter() - started) * 1000
        data = resp.json()
        message = data.get("message", {})
        calls = [
            ToolCall(
                id=f"call_{uuid.uuid4().hex[:12]}",
                name=c["function"]["name"],
                arguments=c["function"].get("arguments") or {},
            )
            for c in message.get("tool_calls") or []
        ]
        return ChatResponse(
            provider=self.name,
            model=request.model,
            text=message.get("content", ""),
            tool_calls=calls,
            stop_reason="tool_use" if calls else data.get("done_reason"),
            usage=Usage(
                input_tokens=data.get("prompt_eval_count", 0),
                output_tokens=data.get("eval_count", 0),
            ),
            latency_ms=latency_ms,
        )

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        try:
            resp = self._http.post("/api/embed", json={"model": model, "input": texts})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(f"ollama embed failed: {exc}") from exc
        embeddings: list[list[float]] = resp.json()["embeddings"]
        return embeddings

    def list_models(self) -> list[str]:
        resp = self._http.get("/api/tags")
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
