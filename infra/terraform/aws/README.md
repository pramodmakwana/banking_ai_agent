# Optional AWS deployment (Terraform)

Runs the stack on AWS: ECS Fargate (API, Celery worker, web app), RDS PostgreSQL 16
with pgvector, ElastiCache Redis, a private S3 bucket for documents, an Application Load
Balancer and secrets in SSM Parameter Store. Region defaults to `eu-west-1` (Ireland).

**This costs money.** Expect roughly USD 60 to 90 a month if left running (load
balancer, three Fargate tasks, RDS and Redis), less where free-tier credits apply.
Run `terraform destroy` when you are done. The local Docker Compose setup is free.

Ollama does not run here. Use `agent_mode = "rules"` (no model calls) or hosted models
through `openai_api_key` / `anthropic_api_key` and `app_env`.

The step-by-step guide is in [docs/deploy.md](../../../docs/deploy.md).
