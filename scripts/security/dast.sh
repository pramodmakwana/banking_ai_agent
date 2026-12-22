#!/usr/bin/env bash
# DAST: OWASP ZAP against the staging stack that is already running on localhost
# (the DAST workflow starts one; locally, `docker compose up -d` plus the seed step).
# It sends attack payloads and creates junk records, so only ever point it at a
# throwaway environment. Reports land in reports/zap.
set -euo pipefail

API="${API:-http://localhost:8000}"
WEB="${WEB:-http://localhost:3000}"
case "$API $WEB" in
  "http://localhost:"*" http://localhost:"*) ;;
  *) echo "Refusing to scan anything but localhost." >&2; exit 2 ;;
esac
# Official image, pinned by digest (tag `stable`, December 2026).
ZAP_IMAGE="${ZAP_IMAGE:-ghcr.io/zaproxy/zaproxy@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c}"
EMAIL="${DAST_EMAIL:-analyst@northbridge.example}"
PASSWORD="${SEED_PASSWORD:-demo-password-1}"
MINUTES="${DAST_MINUTES:-10}"

OUT="$PWD/reports/zap"
mkdir -p "$OUT"
cp .zap/*.conf "$OUT/"
chmod -R a+rwX "$OUT" # ZAP runs as its own user inside the container

TOKEN="$(curl -fsS -X POST "$API/api/v1/auth/login" -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" | sed -E 's/.*"token":"([^"]+)".*/\1/')"

zap() { docker run --rm --network host -v "$OUT:/zap/wrk:rw" "$ZAP_IMAGE" "$@"; }

# Signed-in active scan of every endpoint in the API's OpenAPI document.
AUTH="-config replacer.full_list(0).description=auth -config replacer.full_list(0).enabled=true"
AUTH="$AUTH -config replacer.full_list(0).matchtype=REQ_HEADER -config replacer.full_list(0).matchstr=Authorization"
AUTH="$AUTH -config replacer.full_list(0).regex=false -config replacer.full_list(0).replacement=Bearer\\ $TOKEN"
status=0
zap zap-api-scan.py -t "$API/openapi.json" -f openapi -c api.conf -I -T "$MINUTES" \
  -r api.html -J api.json -w api.md -z "$AUTH" || status=$?

# Passive baseline of the web app's public pages.
zap zap-baseline.py -t "$WEB/login" -c web.conf -I -T 5 \
  -r web.html -J web.json -w web.md || status=$?

echo "Reports: reports/zap (api.html, web.html)"
exit "$status"
