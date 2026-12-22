# Secret rotation

| Secret | Where | Rotate |
|---|---|---|
| `AUTH_SECRET` (sessions and the token for the bank systems API) | `.env` on the server, SSM or a Kubernetes secret | every 90 days, or when someone leaves |
| `DB_PASSWORD` (the app's limited account) | same | every 90 days |
| Database superuser on the server | none: it can only be used inside the database container | nothing to rotate |
| OpenAI, Anthropic, Langfuse keys | same | every 90 days |
| Demo user passwords | database | before sharing the demo |
| AWS credentials for deployment | none stored: OIDC issues them for one hour | nothing to rotate |
| Signing key | none stored: Cosign keyless | nothing to rotate |

## AUTH_SECRET on the demo server

```bash
sed -i "s|^AUTH_SECRET=.*|AUTH_SECRET=$(openssl rand -hex 32)|" .env
dc up -d --no-build backend worker
curl -f http://127.0.0.1:8000/health
```

Everyone is signed out. Always restart the API and the worker together: they share the secret.

## DB_PASSWORD on the demo server

```bash
sed -i "s|^DB_PASSWORD=.*|DB_PASSWORD=$(openssl rand -hex 24)|" .env
dc up -d --no-build          # `migrate` sets the new password, then the API and worker restart
dc exec backend python -m app.db.roles --check
```

## If a secret was committed to git

1. Rotate it first. Deleting the commit does not help: the repository is public and gets copied.
2. Check the provider's usage log for calls you did not make.
3. Find out why gitleaks missed it, and add a rule to `.gitleaks.toml`.
