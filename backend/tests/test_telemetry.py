"""Langfuse export over OTLP (NF-8): headers, and what a model-call span carries."""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core.config import Settings, Stage
from app.core.telemetry import langfuse_exporter, langfuse_target
from app.llm.client import LLMClient
from app.llm.providers.fake import FakeProvider
from app.llm.types import ChatMessage

_memory = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(_memory))
trace.set_tracer_provider(_provider)


def test_langfuse_exporter_needs_key_and_project(settings: Settings) -> None:
    assert langfuse_target(settings) is None and langfuse_exporter(settings) is None
    on = settings.model_copy(
        update={
            "langfuse_secret_key": "sk-lf-test",
            "langfuse_project_id": "proj-1",
            "langfuse_host": "https://us.cloud.langfuse.com/",
        }
    )
    target = langfuse_target(on)
    assert target is not None
    endpoint, headers = target
    assert endpoint == "https://us.cloud.langfuse.com/api/public/otel/v1/traces"
    assert headers == {
        "Authorization": "Bearer sk-lf-test",
        "langfuse-project-id": "proj-1",
        "x-langfuse-ingestion-version": "4",
    }
    assert langfuse_exporter(on) is not None


def test_model_call_span_is_a_generation_without_prompt_text(settings: Settings) -> None:
    _memory.clear()
    client = LLMClient(
        settings.model_copy(update={"llm_cache_enabled": False}),
        providers={"local": FakeProvider(name="local", external=False)},
        stage_targets={s: ("local", "small-model") for s in Stage},
    )
    client.chat(Stage.ASSESS, [ChatMessage.user("Customer Jane Example, DOB 1990-01-01")])
    spans = [s for s in _memory.get_finished_spans() if s.name == "llm.assess"]
    assert spans
    attrs = dict(spans[-1].attributes or {})
    assert attrs["langfuse.observation.type"] == "generation"
    assert attrs["gen_ai.request.model"] == "small-model"
    assert "gen_ai.usage.input_tokens" in attrs
    assert not any("Jane" in str(v) for v in attrs.values())
