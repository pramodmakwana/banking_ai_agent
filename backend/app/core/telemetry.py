"""OpenTelemetry and Langfuse tracing (NF-8).

Two independent exporters, both off by default:

- ``OTEL_ENABLED=true`` sends spans to any OTLP collector (``OTEL_EXPORTER_OTLP_ENDPOINT``).
- ``LANGFUSE_SECRET_KEY`` and ``LANGFUSE_PROJECT_ID`` send the same spans to Langfuse's
  OTLP endpoint (Langfuse Cloud or self-hosted, ``LANGFUSE_HOST``). Agent runs appear as
  traces grouped by case, each agent step as an agent observation and each model call
  as a generation with tokens and cost. Prompt and completion text are never exported.
"""

from __future__ import annotations

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.config import Settings

_configured = False


def langfuse_target(settings: Settings) -> tuple[str, dict[str, str]] | None:
    """Endpoint and headers for Langfuse's OTLP traces endpoint, or None if not configured."""
    if not (settings.langfuse_secret_key and settings.langfuse_project_id):
        return None
    return (
        f"{settings.langfuse_host.rstrip('/')}/api/public/otel/v1/traces",
        {
            "Authorization": f"Bearer {settings.langfuse_secret_key}",
            "langfuse-project-id": settings.langfuse_project_id,
            "x-langfuse-ingestion-version": "4",  # real-time ingestion on Langfuse v4
        },
    )


def langfuse_exporter(settings: Settings) -> OTLPSpanExporter | None:
    target = langfuse_target(settings)
    if target is None:
        return None
    endpoint, headers = target
    return OTLPSpanExporter(endpoint=endpoint, headers=headers)


def setup_tracing(settings: Settings) -> bool:
    """Install a tracer provider with every configured exporter. Safe to call twice."""
    global _configured
    if _configured:
        return True
    exporters: list[OTLPSpanExporter] = []
    if settings.otel_enabled:
        exporters.append(
            OTLPSpanExporter(endpoint=f"{settings.otel_exporter_otlp_endpoint}/v1/traces")
        )
    if (lf := langfuse_exporter(settings)) is not None:
        exporters.append(lf)
    if not exporters:
        return False
    provider = TracerProvider(resource=Resource.create({"service.name": settings.app_name}))
    for exporter in exporters:
        provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _configured = True
    return True


def setup_telemetry(app: FastAPI, settings: Settings) -> None:
    if setup_tracing(settings):
        FastAPIInstrumentor.instrument_app(app)


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None
