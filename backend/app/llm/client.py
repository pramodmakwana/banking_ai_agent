"""The single entry point agent code uses to call models.

Responsibilities, in call order:

1. Resolve which provider and model serve a stage (NF-1).
2. Redact PII before an external provider sees the text (SEC-1).
3. Serve from the response cache when possible (NF-5).
4. Enforce the run budget (NF-6) and retry transient failures (NF-11).
5. Record tokens, cost and latency on the current tracker (NF-4).
6. Validate structured output with one repair retry (NF-3).
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from typing import Any, TypeVar

from opentelemetry import trace
from pydantic import BaseModel, ValidationError
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import ProviderName, Settings, Stage, get_settings
from app.llm.cache import CacheMode, ResponseCache, request_key
from app.llm.pricing import cost_usd
from app.llm.providers.base import LLMProvider, ProviderError, ProviderTimeout
from app.llm.types import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ResponseFormat,
    ToolCall,
    ToolSpec,
)
from app.llm.usage import CallRecord, current_tracker
from app.security.pii import PiiVault

log = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class ExternalImageBlocked(RuntimeError):
    """Images cannot be redacted, so they stay local unless explicitly allowed (SEC-1)."""


class StructuredOutputError(RuntimeError):
    """The model failed to produce valid structured output after the repair retry."""


def _extract_json(text: str) -> str:
    text = _FENCE_RE.sub("", text.strip())
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=0)
    return text[start:]


def build_provider(name: ProviderName, settings: Settings) -> LLMProvider:
    if name == ProviderName.OLLAMA:
        from app.llm.providers.ollama import OllamaProvider

        return OllamaProvider(settings.ollama_base_url, settings.llm_timeout_seconds)
    if name == ProviderName.OPENAI:
        from app.llm.providers.openai_provider import OpenAIProvider

        return OpenAIProvider(
            settings.openai_api_key, settings.llm_timeout_seconds, settings.embedding_dim
        )
    if name == ProviderName.ANTHROPIC:
        from app.llm.providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            settings.anthropic_api_key,
            settings.llm_timeout_seconds,
            effort=settings.anthropic_effort,
            refusal_fallbacks=settings.anthropic_refusal_fallbacks,
        )
    raise ValueError(f"unknown provider {name}")


class LLMClient:
    def __init__(
        self,
        settings: Settings | None = None,
        providers: dict[str, LLMProvider] | None = None,
        cache: ResponseCache | None = None,
        stage_targets: dict[Stage, tuple[str, str]] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._providers: dict[str, LLMProvider] = dict(providers or {})
        self._stage_targets = dict(stage_targets or {})
        if cache is None and self.settings.llm_cache_enabled:
            cache = ResponseCache(self.settings.llm_cache_dir, CacheMode.READ_WRITE)
        self.cache = cache

    # ---- provider resolution ----
    def provider(self, name: str) -> LLMProvider:
        if name not in self._providers:
            self._providers[name] = build_provider(ProviderName(name), self.settings)
        return self._providers[name]

    def target(self, stage: Stage) -> tuple[str, str]:
        if stage in self._stage_targets:
            return self._stage_targets[stage]
        provider, model = self.settings.stage_target(stage)
        return provider.value, model

    def with_targets(self, targets: dict[Stage, tuple[str, str]]) -> LLMClient:
        """A copy that routes some stages elsewhere (used by eval runs and replays)."""
        return LLMClient(
            self.settings, self._providers, self.cache, {**self._stage_targets, **targets}
        )

    # ---- chat ----
    def chat(
        self,
        stage: Stage,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        response_format: ResponseFormat | None = None,
        max_output_tokens: int = 4096,
        vault: PiiVault | None = None,
    ) -> ChatResponse:
        provider_name, model = self.target(stage)
        provider = self.provider(provider_name)
        redact = vault is not None and (provider.external or self.settings.pii_redact_local)
        if (
            provider.external
            and any(m.images for m in messages)
            and not self.settings.allow_external_vision
        ):
            raise ExternalImageBlocked(
                f"images may not be sent to {provider_name} (ALLOW_EXTERNAL_VISION is off)"
            )

        if redact:
            assert vault is not None
            messages = [_redact_message(m, vault) for m in messages]
        request = ChatRequest(
            model=model,
            messages=messages,
            tools=tools or [],
            response_format=response_format,
            max_output_tokens=max_output_tokens,
        )

        tracker = current_tracker.get()
        with tracer.start_as_current_span(f"llm.{stage.value}") as span:
            span.set_attribute("llm.provider", provider_name)
            span.set_attribute("llm.model", model)
            # OpenTelemetry GenAI conventions, which Langfuse reads as a generation.
            # Prompts and completions are not exported: they can hold customer data.
            span.set_attribute("langfuse.observation.type", "generation")
            span.set_attribute("gen_ai.system", provider_name)
            span.set_attribute("gen_ai.request.model", model)
            span.set_attribute("langfuse.observation.metadata.stage", stage.value)
            key = request_key(provider_name, request)
            response = self.cache.get(key) if self.cache else None
            if response is None:
                if tracker:
                    tracker.check_budget()
                response = self._call_with_retry(provider, request)
                response.cost_usd = cost_usd(
                    provider_name,
                    model,
                    response.usage.input_tokens,
                    response.usage.output_tokens,
                    response.usage.cached_input_tokens,
                )
                if self.cache:
                    self.cache.put(key, response)
            span.set_attribute("llm.cached", response.cached)
            span.set_attribute("llm.input_tokens", response.usage.input_tokens)
            span.set_attribute("llm.output_tokens", response.usage.output_tokens)
            span.set_attribute("gen_ai.usage.input_tokens", response.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", response.usage.output_tokens)
            if response.cost_usd is not None:
                span.set_attribute("gen_ai.usage.cost", response.cost_usd)

        if tracker:
            tracker.record(
                CallRecord(
                    stage=stage.value,
                    provider=provider_name,
                    model=model,
                    usage=response.usage,
                    # A cache hit costs nothing now; keep its original cost out of the total.
                    cost_usd=0.0 if response.cached else response.cost_usd,
                    latency_ms=0.0 if response.cached else response.latency_ms,
                    cached=response.cached,
                )
            )

        if redact:
            assert vault is not None
            response = _restore_response(response, vault)
        return response

    @retry(
        retry=retry_if_exception(
            lambda e: isinstance(e, ProviderError) and not isinstance(e, ProviderTimeout)
        ),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, max=8),
        reraise=True,
    )
    def _call_with_retry(self, provider: LLMProvider, request: ChatRequest) -> ChatResponse:
        return provider.chat(request)

    # ---- structured output ----
    def structured(
        self,
        stage: Stage,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        max_output_tokens: int = 4096,
        vault: PiiVault | None = None,
    ) -> T:
        fmt = ResponseFormat(name=schema.__name__, json_schema=schema.model_json_schema())
        history = list(messages)
        last_error: Exception | None = None
        for attempt in range(2):  # first try + one repair retry
            resp = self.chat(
                stage,
                history,
                response_format=fmt,
                max_output_tokens=max_output_tokens,
                vault=vault,
            )
            try:
                return schema.model_validate_json(_extract_json(resp.text))
            except (ValidationError, json.JSONDecodeError, ValueError) as exc:
                last_error = exc
                log.warning("structured output invalid", extra={"attempt": attempt, "stage": stage})
                history = [
                    *history,
                    resp.to_assistant_message(),
                    ChatMessage.user(
                        "Your reply did not match the required JSON schema. "
                        f"Errors: {str(exc)[:1500]}\n"
                        "Reply again with only valid JSON that matches the schema."
                    ),
                ]
        raise StructuredOutputError(str(last_error)) from last_error

    # ---- embeddings ----
    def embed(self, texts: list[str]) -> list[list[float]]:
        name = self.settings.embedding_provider
        model = (
            self.settings.ollama_embed_model
            if name == ProviderName.OLLAMA
            else self.settings.openai_embed_model
        )
        return self.provider(name.value).embed(texts, model)


def _redact_args(args: dict[str, Any], vault: PiiVault) -> dict[str, Any]:
    redacted: dict[str, Any] = json.loads(vault.redact(json.dumps(args)))
    return redacted


def _redact_message(msg: ChatMessage, vault: PiiVault) -> ChatMessage:
    return msg.model_copy(
        update={
            "content": vault.redact(msg.content),
            "tool_calls": [
                c.model_copy(update={"arguments": _redact_args(c.arguments, vault)})
                for c in msg.tool_calls
            ],
            # Provider-native replay blocks hold redacted text already (they came
            # back from the provider), so they pass through unchanged.
        }
    )


def _restore_response(resp: ChatResponse, vault: PiiVault) -> ChatResponse:
    calls = [
        ToolCall(id=c.id, name=c.name, arguments=json.loads(vault.restore(json.dumps(c.arguments))))
        for c in resp.tool_calls
    ]
    # The assistant message for history keeps the redacted form, so the next
    # request to the provider stays redacted.
    assistant = resp.to_assistant_message()
    return resp.model_copy(
        update={
            "text": vault.restore(resp.text),
            "tool_calls": calls,
            "assistant_message": assistant,
        }
    )


@lru_cache
def get_llm_client() -> LLMClient:
    return LLMClient()
