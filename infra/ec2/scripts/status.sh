#!/usr/bin/env bash
# Show whether the demo server is running, and its address.
source "$(dirname "$0")/common.sh"

S="$(state)"
echo "Server $INSTANCE_ID ($REGION): $S"
if [ "$S" = "running" ]; then
  echo "Address: https://$(public_ip)"
  echo "Charging about USD 0.11 to 0.19 an hour. Stop it with ./scripts/stop.sh"
fi
