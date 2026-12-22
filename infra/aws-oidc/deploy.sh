# Runs on the server as root through SSM (main.tf). SSM uses sh, so hand over to bash.
[ -n "${BASH_VERSION:-}" ] || exec bash "$0"
set -euo pipefail
export HOME=/root
REHEARSE="${REHEARSE:-false}"
APP=/opt/banking_ai_agent
REPO=ghcr.io/pramodmakwana
WORKFLOW="https://github.com/pramodmakwana/banking_ai_agent/.github/workflows/release.yml@refs/heads/main"
COSIGN=ghcr.io/sigstore/cosign/cosign@sha256:14c59b6bf8c81a92558aef3628978860e0ca4997797cff8d1bb363d61266134d
BACKEND_IMAGE="$REPO/banking-ai-agent-backend@$BACKEND_DIGEST"
FRONTEND_IMAGE="$REPO/banking-ai-agent-frontend@$FRONTEND_DIGEST"

cd "$APP"
[ -f /var/log/banking-app-ready ] || { echo "First-boot setup has not finished. Try again later."; exit 1; }

# 1. Refuse images that the release workflow on main did not sign.
for image in "$BACKEND_IMAGE" "$FRONTEND_IMAGE"; do
  docker run --rm "$COSIGN" verify "$image" \
    --certificate-identity "$WORKFLOW" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com > /dev/null
  echo "signature ok: $image"
done

# 2. Compose files from the same commit, which must be on main.
if [ "$(git rev-parse --is-shallow-repository)" = true ]; then git fetch -q --unshallow origin main; else git fetch -q origin main; fi
git merge-base --is-ancestor "$COMMIT" FETCH_HEAD || { echo "Commit is not on main."; exit 1; }
PREVIOUS="$(git rev-parse HEAD)"
git checkout -q --detach "$COMMIT"

compose() { docker compose --env-file .env --env-file .env.release -f docker-compose.yml -f docker-compose.ec2.yml -f docker-compose.release.yml "$@"; }
# healthy <tries>: both apps answer, checked every 5 seconds
healthy() {
  for _ in $(seq 1 "$1"); do
    curl -fs -o /dev/null http://127.0.0.1:8000/health && curl -fs -o /dev/null http://127.0.0.1:3000/login && return 0
    sleep 5
  done
  return 1
}
note() { echo "$(date -u +%FT%TZ) $*" | tee -a /var/log/banking-releases.log; }
roll_back() {
  git checkout -q --detach "$PREVIOUS"
  cp .env.release.previous .env.release
  # Releases from before the app had its own database account still sign in as the superuser.
  if grep -q '//bank:bank@' docker-compose.yml; then
    compose up -d --no-build --wait postgres
    compose exec -T postgres psql -q -U bank -d bank -c "ALTER ROLE bank PASSWORD 'bank'" < /dev/null
  fi
  compose up -d --no-build && healthy 60
}

# 3. Deploy, and go back to the last working release if the app does not come up.
if [ "$REHEARSE" = true ] && [ ! -f .env.release ]; then echo "Nothing to roll back to yet. Deploy once first."; exit 1; fi
# The app's own database password. Made once, on this server.
grep -q '^DB_PASSWORD=' .env || printf '\nDB_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> .env
[ -f .env.release ] && cp .env.release .env.release.previous
printf 'BACKEND_IMAGE=%s\nFRONTEND_IMAGE=%s\n' "$BACKEND_IMAGE" "$FRONTEND_IMAGE" > .env.release

tries=60
up=false
compose pull -q backend worker frontend && compose up -d --no-build && up=true
if [ "$up" = true ] && [ "$REHEARSE" = true ]; then
  echo "REHEARSAL: stopping the new API on purpose, to see whether the server recovers."
  healthy 60 || true
  compose stop backend
  tries=3
fi
if [ "$up" = true ] && healthy "$tries"; then
  note "$COMMIT $BACKEND_DIGEST $FRONTEND_DIGEST"
  docker image prune -f > /dev/null
  echo "Deployed $COMMIT"
  exit 0
fi

echo "The new release is not healthy."
compose logs --tail 40 migrate backend frontend || true
[ -f .env.release.previous ] || exit 1
if ! roll_back; then note "ROLLBACK FAILED from $COMMIT to $PREVIOUS"; exit 1; fi
note "rolled back from $COMMIT to $PREVIOUS, healthy again"
[ "$REHEARSE" = true ] || exit 1
echo "REHEARSAL PASSED: the previous release is running again."
