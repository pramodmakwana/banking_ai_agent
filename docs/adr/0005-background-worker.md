# ADR 0005: Celery on Redis for agent and eval runs, inline by default

**Status:** accepted, Phase 2

**Context.** An investigation with hosted or local models takes from seconds to
minutes, and a full eval run takes much longer. Holding an HTTP request open for that
long ties up API workers and fails behind load balancers with short timeouts.

**Decision.** Split run creation from execution (`Investigator.enqueue` and
`run_queued`). With `WORKER_MODE=celery` the API only creates the run and queues its
ID; a Celery worker on Redis executes it. Inline mode remains the default for tests,
notebooks and single-process demos.

**Consequences.** The API stays responsive and workers scale separately. The web app
shows a queued state and the reviewer reloads to see the result. Tasks ack late and
are idempotent on the run's status, so a crashed worker's task is retried safely.
Celery and Redis are the only new infrastructure, and both run in Compose.
