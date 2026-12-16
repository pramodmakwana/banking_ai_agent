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

## Agents (`backend/app/agent`)

The supervisor (`graph.py`) is a LangGraph state machine with fixed edges; the only
branch is the critic's verdict. Each node delegates to one agent module in
`agent/agents/`, and every step is checkpointed with the agent's name, so the trace
shows who did what and any run can be replayed from any node.

| Node | Agent | Writes to state |
|---|---|---|
| `intake` | supervisor | case, application, CRM record (read tools) |
| `extract` | Document Intelligence | documents with typed fields, confidence, page and evidence |
| `cross_check` | Investigation & Analytics | discrepancies with severity, values and evidence |
| `analytics` | Investigation & Analytics | answers from case history (document reuse, prior cases, shared address) |
| `retrieve_policy` | Policy & RAG | cited policy passages for each finding |
| `assess` | Investigation & Analytics | recommendation: decision, risk, rationale, citations |
| `propose_actions` | Action & Integration | draft tool calls, validated against each tool's input model |
| `critic` | Evaluator & Critic | critique: pass, revise or repaired, with issues |
| `await_review` | supervisor | drafts registered as `proposed_actions`; run pauses |
| `execute`, `close` | supervisor | approved actions run through the tool executor |

**Critic loop.** The critic checks that each citation was actually retrieved and
supports the claim, that each finding the rationale relies on exists, that numbers
(dates, amounts, counts) match the evidence, and that proposed actions are allowed for
the decision (no customer email on an escalated fraud case, for example). On blocking
issues it returns `revise` and the supervisor routes back to `assess` with the
critique, at most `max_critic_retries` (default 2) times. After that it repairs the
draft (drops bad citations and disallowed actions), marks the verdict `repaired`, and
the reviewer sees the issues. Checks are deterministic; an LLM judge can be enabled
per stage for citation relevance.

**Text-to-SQL.** The analytics agent asks fixed investigation questions. In `rules`
mode it uses reviewed SQL templates; in `llm` mode the model writes the SQL from a
schema prompt, and any query that fails validation falls back to the reviewed one.
Every query passes `analytics/sql.py`: parsed with sqlglot, a single `SELECT`, only
the views `analytics_cases`, `analytics_documents`, `analytics_customers` and
`analytics_actions`, no
denied functions, `LIMIT 100` enforced. It runs inside `SET TRANSACTION READ ONLY`
with `SET LOCAL ROLE analytics_reader` and a statement timeout, then rolls back. The
views expose only hashed identifiers (`md5(lower(btrim(x)))`), never raw PII.

**Screening (Phase 2).** The investigation agent calls `sanctions.screen` for every
applicant during cross-checking. Each hit becomes a `screening.sanctions` (critical) or
`screening.pep` (major) finding with the listed entry, the name score and whether the
date of birth matched; any screening finding forces escalation, and the critic blocks
any action that would contact the customer. If the screening service fails, the agent
records `screening.unavailable` (critical) instead of treating silence as a clear.

**Source of funds (Phase 2).** When the application declares an annual income, the
agent compares it with evidenced income (payslip annual salary, else gross pay x 12,
else bank statement average credits x 12). A gap above 25 percent is a major finding
that holds the case and requests evidence (SOF-008 1.1, 1.2); expected deposits more
than 50 percent above evidenced income are critical and escalate (SOF-008 2.1); no
evidence at all requests it. The critic recomputes the gap independently.

**Business onboarding (Phase 3).** When the application names a company, intake reads
its registry extract with the `registry.get_company` tool. The investigation agent
checks KYC-004: every holder of more than 25 percent must be declared with the right
share and have an identity document; a company holding more than 25 percent hides the
real owners and escalates; an unknown or inactive company escalates; the company name
must match (legal forms such as Ltd and Limited are equivalent). Screening then covers
the applicant, every declared and registered beneficial owner and the company itself.

**Vision.** Document Intelligence renders PDF pages to images (pypdfium2) and asks the
local vision model (`OLLAMA_VISION_MODEL`, default `qwen2.5vl:7b`) to transcribe them;
if no vision model answers, Tesseract OCR runs instead. The source is stored per
document. Hosted vision is blocked unless `ALLOW_EXTERNAL_VISION=true`.

## Evaluation (`backend/evals`, `evals/`)

- **Golden set v1**: 43 synthetic cases with expected fields, discrepancies, decision,
  citations, actions and forbidden actions, some seeded with case history.
- **Metrics per stage**, grouped by agent (`metrics.AGENT_OF_STAGE`), so the Studio
  shows a scorecard per agent and blames each failure on the first agent that went
  wrong.
- **Gate** (`evals/thresholds.yaml`): absolute floors plus a maximum drop against a
  baseline run; CI fails on a breach.
- **Critic fault injection** (`critic_eval.py`): corrupts correct outputs in 9 ways
  (fake citation, wrong date, unsupported claim, forbidden action, ...) and measures
  catch rate and false positives.
- **Text-to-SQL eval** (`sql_eval.py`): 15 questions with reference answers and 8
  attack queries (writes, base tables, system catalogs, stacked statements) that must
  be blocked.
- Runs are stored in `eval_runs` and `eval_case_results`, each case linked to its
  agent run for replay.

## Background work and tracing (Phase 2)

- `WORKER_MODE=inline` (default): the API process runs agents, and eval runs in a
  thread. `WORKER_MODE=celery`: the API creates the run with status `queued` and sends
  its ID through Redis; the worker (`app/worker.py`) executes it. Tasks ack late and
  skip runs that are no longer queued, so a redelivered message never runs a case
  twice. Compose runs the API, a worker and Redis in this mode.
- Tracing (`app/core/telemetry.py`) exports the same spans to an OTLP collector and/or
  Langfuse. Spans carry GenAI attributes (`gen_ai.request.model`, `gen_ai.usage.*`)
  and Langfuse attributes (session = case, observation types `chain`, `agent`,
  `generation`). Prompt and completion text are deliberately not exported.

## Policy versions

Each policy file carries `version` and `effective_date`; ingesting a new version keeps
the old one. Retrieval picks, per policy, the latest version effective on or before
the case's application date, so a case is always judged by the rules in force when the
customer applied, and replays of old cases stay reproducible.
