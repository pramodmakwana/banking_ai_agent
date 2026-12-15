.PHONY: up down dev-backend dev-frontend migrate test lint eval fmt

up:            ## Start the full stack (Postgres, MinIO, backend, frontend)
	docker compose up --build

down:
	docker compose down

infra:         ## Start only Postgres and MinIO, for running backend/frontend natively
	docker compose up -d postgres minio

migrate:
	cd backend && uv run alembic upgrade head

dev-backend:
	cd backend && uv run uvicorn app.main:app --reload --port 8000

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

llm-check:     ## Ping the configured LLM provider
	cd backend && uv run python -m app.llm.check
