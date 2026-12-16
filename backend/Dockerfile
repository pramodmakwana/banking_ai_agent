# Build from the repository root: docker build -f backend/Dockerfile .
# The image needs the policy corpus (data/) and the golden set (evals/) beside the code.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
# Tesseract: OCR fallback when no vision model is available (DI-2).
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend/ ./
COPY data/ /app/data/
COPY evals/ /app/evals/
RUN useradd --create-home --uid 10001 app \
    && mkdir -p .data /data/documents \
    && chown -R app /app/backend/.data /data/documents
USER app
EXPOSE 8000
ENV PATH="/app/backend/.venv/bin:$PATH"
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
