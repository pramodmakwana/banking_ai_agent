# Banking onboarding AI agent

An AI agent that investigates bank customer onboarding cases end to end. It reads the
customer's documents, checks them against the application and the CRM record, finds
the relevant bank policy and cites it, proposes actions, and waits for a person to
approve them. Every stage is measured against a golden dataset, so model and prompt
changes are judged by numbers, not impressions.

> Status: **Feature complete.** Five cooperating agents handle all five case types end to
> end, with the reviewer web app, the Evaluation Studio, a background worker, Langfuse
> tracing and an optional AWS deployment, all runnable for free on local models.
> Deployment: [docs/deploy.md](docs/deploy.md); cheapest AWS option (one server, about USD 4 a month): [docs/deploy-ec2.md](docs/deploy-ec2.md).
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
| 1 | Identity mismatch between ID document, application and CRM | MVP (done) |
| 2 | Expired or missing document | MVP (done) |
| 3 | Sanctions or PEP screening hit (never auto-cleared) | Phase 2 (done) |
| 4 | Source of funds or income inconsistency | Phase 2 (done) |
| 5 | Business onboarding and beneficial ownership | Phase 3 (done) |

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
- **Every applicant is screened** against sanctions and PEP lists. A match is never
  cleared automatically, the customer is never contacted while it is open (tipping
  off), and a screening outage escalates rather than passes.
- **Cases are judged by the policy in force** on the application date: retrieval only
  searches the policy versions effective then.
- **Append-only audit log** enforced by a database trigger.

### Secure delivery

Every pull request runs Semgrep, CodeQL, dependency and image scans, Checkov and OPA policies.
Merges to `main` produce signed images with an SBOM and build provenance, and the deployment
refuses anything unsigned. GitHub signs in to AWS with short-lived OIDC credentials, so no cloud
key is stored. Images are built once: ZAP attacks a staging copy of those exact images before they
are signed, and production gets the same digests.

- [Controls and evidence](docs/security/controls.md) and [threat model](docs/security/threat-model.md)
- [Policy for AI coding assistants](docs/security/ai-coding-policy.md), [developer playbook](docs/security/developer-playbook.md) and [SDLC assessment](docs/security/sdlc-assessment.md)
- [Runbooks](docs/runbooks/README.md): deploy and roll back, incidents, vulnerabilities, secrets, backups, Kubernetes
- [Report a vulnerability](SECURITY.md)

## Results

Offline, rules-only configuration on golden set v3 (69 cases across five case types),
as run in CI:

| Check | Result |
|---|---|
| Case pass rate, decision accuracy, discrepancy recall | 100% |
| Policy retrieval recall at 5 | 98% |
| Forbidden tool calls | 0 |
| Critic fault injection (10 fault types, 332 faults) | 100% caught, 0 false positives |
| Text-to-SQL: 15 questions, 8 attack queries | 100% correct, 100% of attacks blocked |

Run the same suite against Ollama, OpenAI or Claude from the Evaluation Studio or with
`uv run python -m evals.run --config ../evals/configs/<name>.yaml`.

## Five-minute demo

1. Sign in as `analyst@northbridge.example`. The queue is sorted riskiest first.
2. Open the **date of birth mismatch** case. The passport and application disagree, so
   the agents escalate: see the findings, the cited policy sections and the proposed
   compliance ticket. There is no customer email, because that would tip them off.
3. Open **Agent trace**: the path through the five agents, the SQL the analytics agent
   ran against case history, and the critic's review. Replay from `assess` with another
   model to compare.
4. Open the **source of funds** case with an income gap: the agents hold it and draft a
   document request. Approve the request as the analyst; the mock document service
   records it, and the audit trail shows who approved what.
5. Open the **business** case owned through a nominee company: escalated under KYC-004.
6. In the **Evaluation Studio**, open a run: scorecards per agent, which agent caused
   each failure, expected against actual output, and run comparison with a regression
   gate.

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
| Background work | Celery workers on Redis |
| Observability | OpenTelemetry, Langfuse |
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
make seed-docker               # users, policies, 18 synthetic cases
make seed-docker ARGS=--investigate   # also run the agents on every demo case
```

Open http://localhost:3000 and sign in as `analyst@northbridge.example` with the
password `demo-password-1` (set `SEED_PASSWORD` to change it). Other demo users:
`analyst2@`, `compliance@` and `admin@northbridge.example`.

To run natively instead: `make infra`, `make migrate`, `make seed`, `make dev-backend`
and `make dev-frontend`. Check the model setup with `make llm-check`, and run every
offline evaluation with `make eval-all`.

**Tracing.** Create a free project at [Langfuse](https://langfuse.com), then set
`LANGFUSE_SECRET_KEY` and `LANGFUSE_PROJECT_ID` in `.env` (and `LANGFUSE_HOST` for the
US region or a self-hosted server). Each investigation appears as a trace grouped by
case, with one observation per agent step and one generation per model call.

## Roadmap

| Phase | Scope |
|---|---|
| 0. Foundations (done) | Repository, Docker Compose, provider layer, database schema, audit log, evaluation framework, CI |
| 1. MVP (done) | Case types 1 and 2 end to end, five agents with supervisor and critic, reviewer app, Evaluation Studio, golden set of 43 cases, CI evaluation gate |
| 2. Depth (done) | Sanctions and PEP, source of funds, golden set v2, Langfuse, Celery workers, policy versions |
| 3. Polish (done) | Business onboarding and beneficial ownership, optional Terraform for AWS, deployment guide |

## Repository layout

```
backend/     FastAPI app, agents (app/agent), LLM provider layer, RAG, analytics,
             mock bank systems, review service, migrations, tests, eval runner (evals/)
evals/       Golden datasets, evaluation configs and fixtures
frontend/    Next.js review app and Evaluation Studio
infra/       Local OpenTelemetry collector, optional AWS Terraform, AWS sign-in for GitHub
k8s/         Kubernetes manifests, RBAC and admission policies
policy/      Policy-as-code rules (OPA) with tests
docs/        Architecture, decision records, security controls and runbooks
```

## License

MIT
