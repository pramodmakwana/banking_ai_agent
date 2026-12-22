#!/usr/bin/env bash
# Starts a throwaway staging copy of the stack on localhost, with random secrets and demo data.
# With BACKEND_IMAGE and FRONTEND_IMAGE set (name@sha256:...) it runs exactly those images,
# through the same overlay as production. Without them it builds from this folder.
# Replaces .env, so it only runs on a GitHub runner.
set -euo pipefail

[ "${GITHUB_ACTIONS:-}" = true ] || { echo "Only for GitHub runners: it replaces .env." >&2; exit 2; }

SEED_PASSWORD="$(openssl rand -hex 16)"
echo "::add-mask::$SEED_PASSWORD"
echo "SEED_PASSWORD=$SEED_PASSWORD" >> "$GITHUB_ENV" # the scan signs in with it
cat > .env <<ENV
ENVIRONMENT=staging
AUTH_SECRET=$(openssl rand -hex 32)
SEED_PASSWORD=$SEED_PASSWORD
AGENT_MODE=rules
DOCUMENT_METHOD=rules
RAG_USE_VECTOR=false
DB_PASSWORD=$(openssl rand -hex 24)
DB_ADMIN_LOCK=true
ENV

services=(postgres redis backend worker frontend)
if [ -n "${BACKEND_IMAGE:-}" ]; then
  compose=(docker compose -f docker-compose.yml -f docker-compose.release.yml)
  "${compose[@]}" up -d --no-build --wait --wait-timeout 300 "${services[@]}"
  # Prove that the containers run the images under test and nothing else.
  for pair in "backend $BACKEND_IMAGE" "worker $BACKEND_IMAGE" "frontend ${FRONTEND_IMAGE:?}"; do
    read -r service image <<< "$pair"
    running="$(docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q "$service")")"
    [ "$running" = "$(docker image inspect --format '{{.Id}}' "$image")" ] \
      || { echo "::error::$service does not run $image"; exit 1; }
    echo "$service runs $image"
  done
else
  compose=(docker compose)
  "${compose[@]}" up -d --build --wait --wait-timeout 300 "${services[@]}"
fi
"${compose[@]}" exec -T backend python -m app.seed --rules
# The app must not be able to touch the audit log or its trigger (TM-07).
"${compose[@]}" exec -T backend python -m app.db.roles --check
