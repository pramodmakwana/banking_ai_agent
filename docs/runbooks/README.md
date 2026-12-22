# Runbooks

For whoever operates the service. Commands on the demo server run as root in Session Manager, from
`/opt/banking_ai_agent`, after this line:

```bash
sudo -i
cd /opt/banking_ai_agent
dc() { docker compose --env-file .env --env-file .env.release -f docker-compose.yml -f docker-compose.ec2.yml -f docker-compose.release.yml "$@"; }
```

(Before the first pipeline deployment there is no `.env.release`: use only `docker-compose.yml` and
`docker-compose.ec2.yml`. On your own computer, `docker compose` alone is enough.)

| Runbook | Use it when |
|---|---|
| [deploy-and-rollback.md](deploy-and-rollback.md) | releasing, or a release is bad |
| [incident-response.md](incident-response.md) | something looks like an attack or a leak |
| [vulnerability-triage.md](vulnerability-triage.md) | a scanner or a person reports a weakness |
| [secret-rotation.md](secret-rotation.md) | a secret leaked, or every 90 days |
| [backup-and-restore.md](backup-and-restore.md) | before risky changes, or data is lost |
| [kubernetes.md](kubernetes.md) | running it on a cluster |

Service: web app, API, worker, Postgres, Redis, Ollama, Caddy. Health check: `/health` on the API
and `/login` on the web app. The demo server stops itself after 60 idle minutes or 3 hours, which is
normal and not an incident.
