# Working on this repository

- Requirement IDs (DI, AG, RAG, AX, HR, EV, ES, CI, SEC, NF, DEP) come from the
  requirements doc; reference them in docstrings, tests and PR descriptions.
- Agent code calls models only through `app.llm.LLMClient`, never a provider SDK directly.
- Never log or store raw PII: pass a `PiiVault` to model calls and let the log
  formatter and audit service scrub. All data in the repo is synthetic.
- Write tools never execute without an approved `ProposedAction`.
- Backend: `cd backend && uv run pytest`, `uv run ruff check .`, `uv run mypy app evals`.
  DB tests need Postgres with pgvector (`TEST_DATABASE_URL`).
- Frontend: Next.js 16 with Cache Components; read `frontend/AGENTS.md` first.
  `npm run lint && npm run typecheck && npm run build`.
- Evals: `uv run python -m evals.run --config ../evals/configs/smoke.yaml`.
