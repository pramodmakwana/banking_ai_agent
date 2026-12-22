# Deployment guide

Three ways to run the project:

- **A. On your own computer with Docker Compose.** Free, and the recommended way to
  demo it. Uses local Ollama models.
- **B. On AWS with Terraform.** Optional. Costs money while it runs (about USD 60 to 90
  a month), and has no Ollama, so it uses rules mode or hosted models.
- **C. On one AWS server you switch on for demos.** About USD 4 a month for 10 hours of
  demos, with the same local Ollama models. The cheapest way to show it on AWS:
  [deploy-ec2.md](deploy-ec2.md).

---

## A. Local deployment (Docker Compose)

### 1. Install the tools

| Tool | Why | Check |
|---|---|---|
| Docker Desktop (or Docker Engine with Compose v2) | runs everything | `docker compose version` |
| Git | get the code | `git --version` |
| Ollama | free local models | `ollama --version` |

Give Docker at least 6 GB of memory (Docker Desktop, Settings, Resources).

### 2. Get the code

```bash
git clone https://github.com/pramodmakwana/banking_ai_agent.git
cd banking_ai_agent
```

### 3. Pull the local models

```bash
ollama pull qwen2.5:7b          # chat model (use qwen2.5:14b if you have 16 GB+ RAM)
ollama pull nomic-embed-text    # embeddings for policy search
ollama pull qwen2.5vl:7b        # optional: reads scanned documents
```

Keep Ollama running (the desktop app does this; otherwise `ollama serve`).

**Linux only:** Ollama listens on 127.0.0.1 by default, which containers cannot reach.
Run it with `OLLAMA_HOST=0.0.0.0 ollama serve` (or set that in its systemd unit).

### 4. Configure

```bash
cp .env.example .env
```

Edit `.env`:

- `AUTH_SECRET`: a long random string. Outside development the app refuses to start
  with the default or with fewer than 32 characters. Generate one with
  `python3 -c "import secrets;print(secrets.token_urlsafe(48))"`.
- `SEED_PASSWORD`: the password for the demo users.
- `OLLAMA_CHAT_MODEL`: the model you pulled, for example `qwen2.5:7b`.
- First run tip: set `AGENT_MODE=rules` and `DOCUMENT_METHOD=rules` to check the whole
  stack works without any model, then switch both back to `llm`.

Leave `DATABASE_URL`, `S3_*` and `REDIS_URL` as they are; Compose overrides them.

### 5. Start the stack

```bash
docker compose up --build -d
docker compose ps        # postgres, redis, backend, worker, frontend: running
curl http://localhost:8000/health    # {"status":"ok"}
```

The API applies database migrations on start. The first build takes several minutes.

### 6. Load the demo data

```bash
make seed-docker                       # users, policy corpus, 18 synthetic cases
make seed-docker ARGS=--investigate    # optional: run the agents on every demo case
```

Without `make`: `docker compose exec backend python -m app.seed`.

### 7. Use it

Open http://localhost:3000 and sign in:

| User | Role |
|---|---|
| `analyst@northbridge.example` | analyst: runs agents, approves ordinary actions |
| `analyst2@northbridge.example` | second analyst, for four-eyes approvals |
| `compliance@northbridge.example` | compliance: high-risk approvals and escalations |
| `admin@northbridge.example` | admin: eval runs that can spend money |

The password is your `SEED_PASSWORD`. A five-minute demo path is in the README.

### 8. Run the evaluations

From the Evaluation Studio (Studio, Start a run, `ci-rules`) or the command line:

```bash
docker compose exec backend python -m evals.run --config ../evals/configs/ci-rules.yaml
docker compose exec backend python -m evals.critic_eval
docker compose exec backend python -m evals.sql_eval
```

Use the `ollama` config to score the local models, and `openai` or `claude` after
adding an API key to `.env` (those configs have a budget and need the admin user).

### 9. Optional extras

- **Hosted models:** add `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` to `.env` and set
  `LLM_DEFAULT_PROVIDER` or per-stage `LLM_STAGE_*`, then `docker compose up -d`.
- **Langfuse tracing:** create a free project at langfuse.com, set
  `LANGFUSE_SECRET_KEY` and `LANGFUSE_PROJECT_ID` (and `LANGFUSE_HOST` for the US
  region), then `docker compose up -d`.

### 10. Stop, reset, update

```bash
docker compose down              # stop (data kept)
docker compose down -v           # stop and delete all data
git pull && docker compose up --build -d   # update
```

### Troubleshooting

| Symptom | Fix |
|---|---|
| Every case escalates with "LLM" errors in the run trace | Ollama is not reachable from Docker: check it is running, the model name in `.env`, and on Linux `OLLAMA_HOST=0.0.0.0` |
| The page opens on your PC but not from another device | On purpose: every port listens on 127.0.0.1 only |
| The app cannot write to its data folder after an update from before December 2026 | The containers no longer run as root. Fix the old volumes once: `docker compose run --rm --user 0 --cap-add CHOWN --entrypoint chown backend -R 10001:10001 /data/documents /app/backend/.data /app/evals/runs` |
| Runs stay "queued" | `docker compose logs worker`; the worker must be running and Redis up |
| Port already in use | Stop whatever uses 3000, 5432, 6379, 8000 or 9000, or change the left side of `ports` in `docker-compose.yml` |
| Sign-in fails | Run the seed step; the password is `SEED_PASSWORD` from `.env` at seed time |
| Very slow answers | Use a smaller model (`qwen2.5:7b`) or `AGENT_MODE=rules` |

---

## B. AWS deployment (Terraform, optional)

What it creates: ECS Fargate services for the API, the worker and the web app, RDS
PostgreSQL 16, ElastiCache Redis, a private S3 bucket for documents, an Application Load
Balancer, CloudWatch logs and secrets in SSM Parameter Store, in `eu-west-1` by default.
See [infra/terraform/aws](../infra/terraform/aws).

### 1. Install and sign in

- AWS CLI v2, signed in with an account that can create these resources
  (`aws sts get-caller-identity` should work).
- Terraform 1.6 or newer.
- Docker with `buildx`.
- Set a budget alert in AWS Billing first, so a forgotten stack cannot surprise you.

### 2. Configure

```bash
cd infra/terraform/aws
cp terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars`. Keep `agent_mode = "rules"` for a zero-model-cost demo, or add
`openai_api_key` and set `agent_mode = "llm"` with stage settings in `app_env`.

### 3. Create the image repositories

```bash
terraform init
terraform apply -target=aws_ecr_repository.backend -target=aws_ecr_repository.frontend
```

### 4. Build and push the images

Fargate runs `linux/amd64`, so build for that platform (important on Apple Silicon):

```bash
REGION=eu-west-1
BACKEND=$(terraform output -raw ecr_backend)
FRONTEND=$(terraform output -raw ecr_frontend)
aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin ${BACKEND%%/*}

cd ../../..   # repository root
docker buildx build --platform linux/amd64 -f backend/Dockerfile -t $BACKEND:v1 --push .
docker buildx build --platform linux/amd64 -t $FRONTEND:v1 --push frontend
cd infra/terraform/aws
```

Use the same tag as `image_tag` in `terraform.tfvars`. Tags cannot be overwritten (the
registry is immutable), so every new build needs a new tag.

### 5. Create everything else

```bash
terraform apply
```

This takes about 10 to 15 minutes (RDS is the slow part). Then:

```bash
terraform output url             # the address of the app
eval "$(terraform output -raw seed_command)"   # load demo users, policies and cases
```

Watch the seed task in the ECS console (Clusters, Tasks) or CloudWatch logs
(`/ecs/onboarding-agent`). When it finishes, open the URL and sign in as in A.7.

### 6. Update after code changes

Build and push with a new tag (for example `v2`), set `image_tag = "v2"`, and run
`terraform apply`. Migrations run when the API starts.

### 7. Tear down

```bash
terraform destroy
```

The bucket, repositories and database are set to be deletable, because the stack holds
synthetic demo data only. For anything real, turn on `deletion_protection`, final
snapshots and HTTPS (`certificate_arn`) first.

### Notes

- The load balancer serves HTTP unless you pass `certificate_arn`. Do not put real
  personal data into a demo stack.
- The mock bank systems are reachable only inside the VPC.
- Policy search uses full-text search in the cloud (`RAG_USE_VECTOR=false`) because
  there is no Ollama. To use vector search, set `EMBEDDING_PROVIDER=openai`,
  `EMBEDDING_DIM=768` and `RAG_USE_VECTOR=true` in `app_env`, then re-seed.
