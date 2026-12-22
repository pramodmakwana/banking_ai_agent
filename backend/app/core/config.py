"""Application settings, loaded from environment variables (and `.env`)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderName(StrEnum):
    OLLAMA = "ollama"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class Stage(StrEnum):
    """Agent stages that can each run on their own provider and model (NF-1)."""

    CLASSIFY = "classify"
    EXTRACT = "extract"
    CROSS_CHECK = "cross_check"
    ASSESS = "assess"
    PROPOSE = "propose"
    JUDGE = "judge"
    VISION = "vision"
    DEFAULT = "default"


DEV_AUTH_SECRET = "dev-only-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "banking-ai-agent"
    environment: str = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://bank:bank@localhost:5432/bank"

    storage_backend: str = "local"  # local | s3 (MinIO locally, AWS S3 in the cloud)
    local_storage_dir: str = ".data/documents"
    max_upload_bytes: int = 10 * 1024 * 1024  # DI-1
    document_method: str = "llm"  # llm | rules

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "onboarding-documents"

    # ---- LLM providers ----
    llm_default_provider: ProviderName = ProviderName.OLLAMA
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 2

    # Per-stage overrides as "provider:model", e.g. "openai:gpt-5-mini".
    llm_stage_classify: str | None = None
    llm_stage_extract: str | None = None
    llm_stage_cross_check: str | None = None
    llm_stage_assess: str | None = None
    llm_stage_propose: str | None = None
    llm_stage_judge: str | None = None
    llm_stage_vision: str | None = None

    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen2.5:14b"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_vision_model: str = "qwen2.5vl:7b"  # or llama3.2-vision

    # ---- Vision (DI-2) ----
    # Scans and photos go to a vision model first; Tesseract OCR is the fallback.
    vision_enabled: bool = True
    # Images cannot be redacted, so sending them to a hosted model is opt-in (SEC-1).
    allow_external_vision: bool = False

    openai_api_key: str | None = None
    openai_chat_model: str = "gpt-5-mini"
    openai_embed_model: str = "text-embedding-3-small"

    anthropic_api_key: str | None = None
    anthropic_chat_model: str = "claude-opus-5-5"
    anthropic_effort: str = "medium"
    anthropic_refusal_fallbacks: bool = True

    embedding_provider: ProviderName = ProviderName.OLLAMA
    embedding_dim: int = 768

    # ---- Retrieval (RAG-2, RAG-3, RAG-5) ----
    rag_reranker: str = "none"  # none | bge
    rag_reranker_model: str = "BAAI/bge-reranker-base"
    rag_top_k: int = 5
    rag_candidates: int = 25
    rag_min_similarity: float = 0.5

    # ---- Mock enterprise systems (AX-1, AX-6) ----
    mock_systems_url: str = "http://localhost:8000/mock"
    mock_failure_rate: float = 0.0  # share of calls that fail with 503 or a timeout
    mock_latency_ms: int = 0
    tool_timeout_seconds: float = 10.0

    # ---- Sign-in (SEC-5) ----
    # Signs session tokens. The app refuses to start outside dev with the default or a
    # short value (TM-02).
    auth_secret: str = DEV_AUTH_SECRET
    auth_token_ttl_minutes: int = 12 * 60
    # Failed sign-ins allowed per email address in the window before a 429 (TM-05).
    login_max_failures: int = 10
    login_window_minutes: int = 15

    # ---- MCP over HTTP (AX-2, TM-08) ----
    mcp_url: str = "http://127.0.0.1:8001/mcp"  # the audience that MCP tokens are bound to
    mcp_calls_per_minute: int = 60

    # ---- Safety (SEC-1) ----
    pii_redact_local: bool = False

    # ---- Cost controls (NF-5, NF-6) ----
    llm_cache_enabled: bool = True
    llm_cache_dir: str = ".data/llm-cache"
    eval_run_budget_usd: float = 2.00

    # ---- Agent (AG-*) ----
    # "llm" uses the configured models; "rules" runs the deterministic baseline with
    # no model calls at all (useful for a demo with no LLM available).
    # Background work: "inline" runs agents in the API process (simple, used in tests);
    # "celery" queues agent runs and eval runs on Redis for the worker service.
    worker_mode: str = "inline"  # inline | celery
    redis_url: str = "redis://localhost:6379/0"
    agent_mode: str = "llm"
    rag_use_vector: bool = True
    agent_min_confidence: float = 0.6

    # ---- Agent limits (AG-5) ----
    agent_max_steps: int = 25
    agent_max_tool_calls: int = 15

    # ---- Observability (NF-8) ----
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "http://localhost:4318"
    # Langfuse over OTLP (Phase 2). Set both the secret key and project ID to enable.
    langfuse_host: str = "https://cloud.langfuse.com"  # EU; US: https://us.cloud.langfuse.com
    langfuse_secret_key: str | None = None
    langfuse_project_id: str | None = None

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @model_validator(mode="after")
    def _require_real_secret(self) -> Self:
        if self.environment != "dev" and (
            self.auth_secret == DEV_AUTH_SECRET or len(self.auth_secret) < 32
        ):
            raise ValueError(
                "AUTH_SECRET must be a random value of at least 32 characters outside dev"
            )
        return self

    def default_model_for(self, provider: ProviderName) -> str:
        return {
            ProviderName.OLLAMA: self.ollama_chat_model,
            ProviderName.OPENAI: self.openai_chat_model,
            ProviderName.ANTHROPIC: self.anthropic_chat_model,
        }[provider]

    def stage_target(self, stage: Stage) -> tuple[ProviderName, str]:
        """Resolve which provider and model a stage runs on."""
        override: str | None = getattr(self, f"llm_stage_{stage.value}", None)
        if override:
            provider_str, _, model = override.partition(":")
            provider = ProviderName(provider_str.strip())
            if not model.strip() and stage == Stage.VISION and provider == ProviderName.OLLAMA:
                return provider, self.ollama_vision_model
            return provider, model.strip() or self.default_model_for(provider)
        if stage == Stage.VISION and self.llm_default_provider == ProviderName.OLLAMA:
            return ProviderName.OLLAMA, self.ollama_vision_model
        return self.llm_default_provider, self.default_model_for(self.llm_default_provider)


@lru_cache
def get_settings() -> Settings:
    return Settings()
