# Banking onboarding AI agent

An AI agent that investigates bank customer onboarding cases end to end. It reads the
customer's documents, checks them against the application and the CRM record, finds
the relevant bank policy and cites it, proposes actions, and waits for a person to
approve them. Every stage is measured against a golden dataset, so model and prompt
changes are judged by numbers, not impressions.

> Status: **Phase 0, foundations.** The scaffold, model provider layer, database schema,
> audit log and evaluation framework are being built. See [Roadmap](#roadmap).
> All customers, documents and policies in this repository are synthetic.

## Why this project

Banks onboard thousands of customers a week, and a large share of cases stop on an
exception: a name that differs between passport and application, an expired proof of
address, a sanctions list near-match. Each one needs an analyst to gather evidence,
look up policy and decide. This project shows how an AI agent can do the legwork
while staying inside the controls a bank needs:

- **The agent reads freely but changes nothing on its own.** Write actions become
  proposals that a reviewer approves, edits, rejects or escalates.
- **Every policy claim carries a citation** to the exact policy section it relies on.
- **Everything is recorded** in an append-only audit log, with a trace ID per run.
- **PII is redacted** before any text reaches an external model provider.
- **Evaluation is the centrepiece**: per-stage metrics, model comparison, failure
  analysis, deterministic replay and a CI gate that blocks regressions.

## The six modules

| Module | What it does |
|---|---|
| Document Intelligence | Classifies uploaded documents and extracts typed fields with confidence and source location, then validates them with deterministic rules |
| AI Investigation Agent | A LangGraph state machine: intake, extract, cross-check, retrieve policy, assess, propose actions, await review, execute, close |
| Enterprise RAG | Hybrid search (Postgres full-text plus pgvector) with reciprocal rank fusion and a cross-encoder reranker, returning cited policy passages |
| Action Execution | Mock CRM, core banking, document request and case management systems, exposed as REST services and as MCP tools, with read/write permissions enforced on the server |
| Human Review | Case queue and case view where a reviewer approves, edits, rejects or escalates each proposed action; corrections feed the golden dataset |
| AI Evaluation Studio | Runs the golden dataset against any configuration, compares runs side by side (for example OpenAI against Claude), groups failures and replays any case from any step |

## Case types

| # | Case type | Phase |
|---|---|---|
| 1 | Identity mismatch between ID document, application and CRM | MVP |
| 2 | Expired or missing document | MVP |
| 3 | Sanctions or PEP screening hit (never auto-cleared) | Phase 2 |
| 4 | Source of funds or income inconsistency | Phase 2 |
| 5 | Business onboarding and beneficial ownership | Phase 3 |

## Architecture

```mermaid
flowchart LR
    UI[Next.js review app and Evaluation Studio] --> API[FastAPI backend]
    API --> G[LangGraph investigation agent]
    G --> LLM[LLM client: Ollama, OpenAI or Claude per stage]
    G --> RAG[Hybrid retrieval and reranker]
    G --> MCP[MCP tool server]
    MCP --> MOCK[Mock CRM, core banking, document request, case management]
    RAG --> PG[(Postgres with pgvector)]
    API --> PG
    API --> S3[(MinIO or S3 document store)]
    EV[Evaluation runner] --> G
    G -. traces .-> OTEL[OpenTelemetry, later Langfuse]
```

The evaluation runner drives the same agent the reviewers use, so every score
reflects the real flow. Write tools run only after a reviewer approves them.

## Model providers

One interface covers chat, tool calling, structured output and embeddings, with
adapters for **Ollama**, **OpenAI** and **Anthropic Claude**. The provider and model
are configuration, set per stage, so a small local model can classify documents while
a hosted model assesses the case.

- **Ollama** is the default for development and CI, so day-to-day work costs nothing.
- **OpenAI** is the primary provider for demos and headline results.
- **Claude** is the comparison model in the Evaluation Studio.

The client also caches responses by request hash (repeat runs and replays are free),
tracks tokens, cost and latency per stage, and stops a run when it hits its budget.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind CSS |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic |
| AI models | OpenAI, Anthropic Claude, Ollama for local development |
| Agent orchestration | LangGraph |
| Tool integration | MCP and REST |
| Retrieval | Postgres full-text, pgvector, reciprocal rank fusion, bge reranker |
| Database and storage | PostgreSQL, MinIO locally, S3 in the cloud |
| Evaluation | pytest and a custom evaluation framework |
| Observability | OpenTelemetry, Langfuse in Phase 2 |
| DevOps | Docker Compose, GitHub Actions, Terraform for optional AWS |

## Getting started

Requirements: Docker, [uv](https://docs.astral.sh/uv/), Node.js 22, and
[Ollama](https://ollama.com) for local models.

```bash
# 1. Local models
ollama pull qwen2.5:14b        # or qwen2.5:7b / llama3.1:8b on smaller machines
ollama pull nomic-embed-text

# 2. Configuration
cp .env.example .env           # add OPENAI_API_KEY / ANTHROPIC_API_KEY only when you need them

# 3. Run everything
docker compose up --build      # API on :8000, web app on :3000
```

To run the backend natively instead: `make infra`, `make migrate`, `make dev-backend`.
Check the model setup with `make llm-check`.

## Roadmap

| Phase | Scope |
|---|---|
| 0. Foundations | Repository, Docker Compose, provider layer, database schema, audit log, evaluation framework, CI |
| 1. MVP | Case types 1 and 2 end to end, all six modules in a thin version, golden set of 30 to 50 cases, CI evaluation gate |
| 2. Depth | Sanctions and PEP, source of funds, Langfuse, Celery workers, first cloud deployment |
| 3. Polish | Business onboarding and beneficial ownership, optional Terraform for AWS, demo video |

## Repository layout

```
backend/     FastAPI app, LLM provider layer, database models and migrations, tests
evals/       Golden datasets, evaluation configs and fixtures
frontend/    Next.js review app and Evaluation Studio
infra/       Local OpenTelemetry collector, later Terraform
docs/        Architecture notes and decision records
```

## License

MIT
