#!/bin/sh
# Starts Caddy with a certificate for the server's current public IP address, which changes at
# every start. The container runs this again after each start, so nothing else has to know it.
set -eu
if [ -z "${SITE_IP:-}" ]; then
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    SITE_IP="$(wget -qO- -T 5 https://checkip.amazonaws.com | tr -d '[:space:]')" || true
    [ -n "$SITE_IP" ] && break
    sleep 3
  done
fi
echo "$SITE_IP" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || { echo "No public IP address found."; exit 1; }
export SITE_IP
export ACME_DIRECTORY="${ACME_DIRECTORY:-https://acme-v02.api.letsencrypt.org/directory}"
echo "Serving https://$SITE_IP"
exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
