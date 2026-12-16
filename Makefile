.PHONY: up down infra dev-backend dev-worker dev-frontend migrate seed seed-docker test lint eval eval-all fmt llm-check

up:            ## Start the full stack (Postgres, MinIO, backend, frontend)
	docker compose up --build

down:
	docker compose down

infra:         ## Start only Postgres and MinIO, for running backend/frontend natively
	docker compose up -d postgres minio redis

migrate:
	cd backend && uv run alembic upgrade head

seed:          ## Demo users, policies, 18 synthetic cases (add ARGS=--investigate with the API running)
	cd backend && uv run python -m app.seed $(ARGS)

seed-docker:   ## Same as seed, inside the running Compose backend
	docker compose exec backend python -m app.seed $(ARGS)

dev-backend:
	cd backend && uv run uvicorn app.main:app --reload --port 8000

dev-worker:    ## Celery worker (set WORKER_MODE=celery on the API too)
	cd backend && uv run celery -A app.worker worker --loglevel=info

dev-frontend:
	cd frontend && npm run dev

test:
	cd backend && uv run pytest

lint:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy app
	cd frontend && npm run lint && npm run typecheck

fmt:
	cd backend && uv run ruff format . && uv run ruff check --fix .

eval:          ## Run the golden-set evaluation (offline smoke config by default)
	cd backend && uv run python -m evals.run --config ../evals/configs/smoke.yaml

eval-all:      ## Agent eval gate + critic fault injection + text-to-SQL safety (all offline)
	cd backend && uv run python -m evals.run --config ../evals/configs/ci-rules.yaml
	cd backend && uv run python -m evals.critic_eval
	cd backend && uv run python -m evals.sql_eval

llm-check:     ## Ping the configured LLM provider
	cd backend && uv run python -m app.llm.check
