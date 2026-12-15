"""Celery worker for agent runs and evaluation runs (NF-3, Phase 2).

Start it with ``celery -A app.worker worker --loglevel=info`` and set
``WORKER_MODE=celery`` on the API. In ``inline`` mode (the default) nothing here is
used and the API does the work itself.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from celery import Celery

from app.core.config import get_settings
from app.core.telemetry import setup_tracing

log = logging.getLogger(__name__)

_settings = get_settings()
setup_tracing(_settings)
celery_app = Celery("onboarding", broker=_settings.redis_url, backend=_settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # a crashed worker's task is redelivered
    worker_prefetch_multiplier=1,  # agent runs are long; take one at a time
    task_serializer="json",
    accept_content=["json"],
    result_expires=3600,
)


@celery_app.task(name="agent.investigate")
def investigate(run_id: str) -> str:
    """Execute a queued agent run created by ``Investigator.enqueue``."""
    from app.agent.factory import build_investigator, default_agent_config
    from app.db.models import AgentRun
    from app.db.session import get_sessionmaker

    with get_sessionmaker()() as db:
        run = db.get(AgentRun, uuid.UUID(run_id))
        if run is None:
            log.warning("queued run %s not found", run_id)
            return "missing"
        if run.status != "queued":
            return run.status  # redelivered after it already ran
        cfg = default_agent_config(
            {k: v for k, v in (run.config or {}).items() if k != "usage_by_stage"}
        )
        try:
            build_investigator(db, cfg).run_queued(run)
            db.commit()
        except Exception as exc:
            db.rollback()
            failed = db.get(AgentRun, uuid.UUID(run_id))
            if failed is not None:
                failed.status = "failed"
                failed.error = f"worker: {type(exc).__name__}: {exc}"[:2000]
                db.commit()
            raise
        return run.status


@celery_app.task(name="evals.run")
def run_eval(eval_run_id: str, cfg: dict[str, Any]) -> None:
    from app.api.routes.evals import execute_eval

    execute_eval(uuid.UUID(eval_run_id), cfg)
