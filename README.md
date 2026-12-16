# Banking onboarding AI agent

An AI agent that investigates bank customer onboarding cases end to end. It reads the
customer's documents, checks them against the application and the CRM record, finds
the relevant bank policy and cites it, proposes actions, and waits for a person to
approve them. Every stage is measured against a golden dataset, so model and prompt
changes are judged by numbers, not impressions.

> Status: **MVP.** Five cooperating agents, the reviewer web app and the Evaluation
> Studio run end to end on free local models. See [Roadmap](#roadmap).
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

## Five agents, one supervisor

The investigation is split between five specialist agents. A deterministic LangGraph
supervisor moves one shared case state between them; agents never call each other, so
every hand-off is visible in the trace and replayable from any step.

| Agent | Job | Techniques |
|---|---|---|
| Document Intelligence | Classify each upload and extract typed fields with confidence, page and evidence | Local vision model (Ollama `qwen2.5vl`), Tesseract OCR fallback, structured output, deterministic validators (MRZ checksums, expiry) |
| Policy & RAG | Find the policy sections that govern each finding and cite them | Postgres full-text plus pgvector, reciprocal rank fusion, reranking, `POLICY#section` citations |
| Investigation & Analytics | Cross-check documents, application and CRM, query case history, assess risk and recommend a decision | Rule and model cross-checks, read-only text-to-SQL over allow-listed views, structured reasoning |
| Action & Integration | Draft the follow-up: CRM updates, document requests, tickets, customer emails | MCP and REST tools; writes become proposals and run only after a reviewer approves |
| Evaluator & Critic | Check the draft before a person sees it: are citations real and relevant, is every claim backed by evidence, do the numbers match, are the actions allowed | Deterministic checks plus an optional model judge; sends the case back to investigation up to twice, then repairs what it can |

```mermaid
flowchart LR
    intake --> extract[Document Intelligence]
    extract --> cross[Cross-check]
    cross --> analytics[Analytics: text-to-SQL]
    analytics --> rag[Policy & RAG]
    rag --> assess[Assess]
    assess --> propose[Action & Integration: draft]
    propose --> critic{Evaluator & Critic}
    critic -- revise, at most 2 times --> assess
    critic -- pass or repaired --> review[Human review]
    review -- approved actions only --> execute[Execute tools] --> close
```

Around the agents sit the **Human Review** app (case queue, evidence, citations,
approve, edit, reject or escalate each action, four-eyes approval on high-risk cases)
and the **AI Evaluation Studio** (run the golden set against any model configuration,
metrics per agent, which agent caused each failure, side-by-side comparison, replay).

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
    API --> SUP[LangGraph supervisor and five agents]
    SUP --> LLM[LLM client: Ollama, OpenAI or Claude per stage]
    SUP --> RAG[Hybrid retrieval and reranker]
    SUP --> SQL[Read-only analytics views]
    SUP --> MCP[MCP and REST tools]
    MCP --> MOCK[Mock CRM, core banking, documents, tickets, email]
    RAG --> PG[(Postgres with pgvector)]
    SQL --> PG
    API --> PG
    API --> S3[(Local disk, MinIO or S3 documents)]
    EV[Evaluation runner] --> SUP
    SUP -. traces .-> OTEL[OpenTelemetry]
```

The evaluation runner drives the same agents the reviewers use, so every score
reflects the real flow. More detail in [docs/architecture.md](docs/architecture.md)
and the decision records in [docs/adr](docs/adr).

### Safety controls

- **Writes need a person.** Agents can only draft actions. A reviewer approves each one;
  high-risk actions and high-risk cases need two different approvers.
- **Text-to-SQL cannot leak or change data.** Model-written SQL is parsed and must be a
  single `SELECT` over allow-listed views that expose hashed identifiers only. It runs
  in a read-only transaction, under a database role that can read nothing else, with
  a timeout and a row limit, and is always rolled back.
- **Documents stay local.** Images go to the local vision model; they are sent to a
  hosted model only if `ALLOW_EXTERNAL_VISION=true`. Text sent to hosted models has
  PII replaced with placeholders.
- **Prompt injection in documents is treated as data**, flagged as a finding and
  escalated.
- **Append-only audit log** enforced by a database trigger.

## Results

Offline, rules-only configuration on golden set v1 (43 cases), as run in CI:

| Check | Result |
|---|---|
| Case pass rate, decision accuracy, discrepancy recall | 100% |
| Policy retrieval recall at 5 / MRR | 97% / 0.88 |
| Forbidden tool calls | 0 |
| Critic fault injection (9 fault types, 216 faults) | 100% caught, 0 false positives |
| Text-to-SQL: 15 questions, 8 attack queries | 100% correct, 100% of attacks blocked |

Run the same suite against Ollama, OpenAI or Claude from the Evaluation Studio or with
`uv run python -m evals.run --config ../evals/configs/<name>.yaml`.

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
ollama pull qwen2.5vl:7b       # optional: reads scanned documents (Tesseract OCR is the fallback)

# 2. Configuration
cp .env.example .env           # add OPENAI_API_KEY / ANTHROPIC_API_KEY only when you need them

# 3. Run everything
docker compose up --build      # API on :8000, web app on :3000

# 4. Demo data (in a second terminal)
make seed-docker               # users, policies, 12 synthetic cases
make seed-docker ARGS=--investigate   # also run the agents on every demo case
```

Open http://localhost:3000 and sign in as `analyst@northbridge.example` with the
password `demo-password-1` (set `SEED_PASSWORD` to change it). Other demo users:
`analyst2@`, `compliance@` and `admin@northbridge.example`.

To run natively instead: `make infra`, `make migrate`, `make seed`, `make dev-backend`
and `make dev-frontend`. Check the model setup with `make llm-check`, and run every
offline evaluation with `make eval-all`.

## Roadmap

| Phase | Scope |
|---|---|
| 0. Foundations (done) | Repository, Docker Compose, provider layer, database schema, audit log, evaluation framework, CI |
| 1. MVP (done) | Case types 1 and 2 end to end, five agents with supervisor and critic, reviewer app, Evaluation Studio, golden set of 43 cases, CI evaluation gate |
| 2. Depth | Sanctions and PEP, source of funds, Langfuse, Celery workers, first cloud deployment |
| 3. Polish | Business onboarding and beneficial ownership, optional Terraform for AWS, demo video |

## Repository layout

```
backend/     FastAPI app, agents (app/agent), LLM provider layer, RAG, analytics,
             mock bank systems, review service, migrations, tests, eval runner (evals/)
evals/       Golden datasets, evaluation configs and fixtures
frontend/    Next.js review app and Evaluation Studio
infra/       Local OpenTelemetry collector, later Terraform
docs/        Architecture notes and decision records
```

## License

MIT
