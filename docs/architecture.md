# Architecture

## Request flow

1. A case is created with its application form and CRM reference, and documents are
   uploaded to object storage (MinIO locally, S3 in the cloud).
2. The investigation agent (LangGraph) runs the case through its nodes: intake,
   extract, cross-check, retrieve policy, assess, propose actions, await review,
   execute, close. State is checkpointed after every node (`graph_checkpoints`), so a
   case can pause for review and any run can be replayed from any node.
3. Read tools (CRM lookup, core banking status) run automatically. Write tools only
   create a `proposed_actions` row until a reviewer approves it.
4. Every step, tool call, proposal and human decision lands in `audit_log`, which the
   database refuses to update or delete.

## LLM layer (`backend/app/llm`)

```
agent node ──> LLMClient.chat / .structured(stage, ...)
                 │ resolve stage -> provider:model      (config, per stage)
                 │ redact PII (external providers)      (PiiVault)
                 │ cache lookup by request hash         (ResponseCache)
                 │ budget check, retry on ProviderError (UsageTracker, tenacity)
                 ▼
         OllamaProvider | OpenAIProvider | AnthropicProvider | FakeProvider
```

- **Providers** translate one neutral message format (`ChatMessage`, `ToolSpec`,
  `ToolCall`) to each API: Ollama `/api/chat`, the OpenAI Responses API and the
  Anthropic Messages API. Provider-native blocks (Claude thinking blocks, OpenAI
  reasoning items) are kept on the assistant message and replayed unchanged inside
  a tool loop.
- **Structured output** asks for a JSON schema from the Pydantic model and validates
  the reply, with one repair retry that shows the model its validation errors.
- **The cache** stores responses on disk keyed by a hash of the redacted request. In
  `replay` mode a miss is an error, which is how CI scores the agent offline.
- **Cost** comes from `pricing.py`. A model without a configured price reports
  unknown cost rather than a guess.

## PII

Names cannot be found reliably with patterns, so the case record registers its known
sensitive values (names, dates of birth, document numbers, addresses) with a
per-case `PiiVault`, and patterns catch emails, phone numbers, account and document
numbers. External providers only see placeholders such as `[[PII:NAME:1]]`; tool
call arguments are restored before the tool runs. Logs and audit payloads pass
through an irreversible scrubber, and a test fails if a known value reaches a log.

## Data model

See `backend/app/db/models.py`. Main tables: `cases`, `documents`, `agent_runs`,
`graph_checkpoints`, `tool_calls`, `proposed_actions`, `reviewer_feedback`,
`audit_log`, `policy_documents`, `policy_chunks` (with a generated `tsvector` and an
HNSW `vector(768)` index), `eval_runs`, `eval_case_results`, `users`.
