from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import cases, documents, health, policies
from app.core.config import get_settings
from app.core.context import trace_id_var
from app.core.logging import configure_logging
from app.core.telemetry import current_trace_id, setup_telemetry
from app.mock_systems.service import router as mock_router


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="Banking onboarding AI agent",
        version="0.1.0",
        description="Investigates onboarding cases, cites policy, proposes actions for human "
        "approval, and measures itself.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def trace_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace_id = current_trace_id() or uuid.uuid4().hex
        token = trace_id_var.set(trace_id)
        try:
            response = await call_next(request)
        finally:
            trace_id_var.reset(token)
        response.headers["x-trace-id"] = trace_id
        return response

    app.include_router(health.router)
    app.include_router(cases.router)
    app.include_router(policies.router)
    app.include_router(documents.router)
    app.include_router(mock_router)
    setup_telemetry(app, settings)
    return app


app = create_app()
