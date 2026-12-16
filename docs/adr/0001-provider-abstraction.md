# ADR 0001: Own provider abstraction instead of a framework wrapper

**Status:** accepted, Phase 0

**Context.** The agent must run on local Ollama models for free development, on OpenAI
for headline results and on Claude for comparison, switchable per stage. We also need
PII redaction, a response cache for replay, cost tracking and budgets around every call.

**Decision.** A small `LLMClient` facade over thin adapters for each provider's own SDK
or HTTP API, rather than routing through a generic wrapper.

**Consequences.** Each adapter is about 150 lines and uses the provider's current API
features directly (the OpenAI Responses API, Claude adaptive thinking and refusal
fallbacks). Redaction, caching and accounting live in one place. LangGraph nodes call
`LLMClient`, so swapping a model is configuration, and the evaluation runner can route
any stage to any model.
