# Build from the repository root: docker build -f backend/Dockerfile .
# The image needs the policy corpus (data/) and the golden set (evals/) beside the code.
# Base images are pinned by digest; Dependabot proposes updates (docs/security/controls.md).
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/backend
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
# Tesseract: OCR fallback when no vision model is available (DI-2).
# The upgrade takes security fixes released after the base image; pip is not needed at run time.
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/* \
    && pip uninstall -y pip
WORKDIR /app/backend
ENV PYTHONUNBUFFERED=1 PATH="/app/backend/.venv/bin:$PATH"
COPY --from=build /app/backend/.venv ./.venv
COPY backend/ ./
COPY data/ /app/data/
COPY evals/ /app/evals/
# The code stays owned by root; the app user can write only to these three folders.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p .data /data/documents /app/evals/runs \
    && chown -R app /app/backend/.data /data/documents /app/evals/runs
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
