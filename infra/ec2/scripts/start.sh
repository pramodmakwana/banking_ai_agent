#!/usr/bin/env bash
# Start the demo server and print its address (it changes on every start).
source "$(dirname "$0")/common.sh"

echo "Starting $INSTANCE_ID in $REGION ..."
aws_text ec2 start-instances --instance-ids "$INSTANCE_ID" > /dev/null
aws --region "$REGION" ec2 wait instance-running --instance-ids "$INSTANCE_ID"
IP="$(public_ip)"
echo "Server is running. Waiting for the app at https://$IP (about 1 to 2 minutes) ..."
for _ in $(seq 1 60); do
  if curl -fsk -o /dev/null --max-time 5 "https://$IP/"; then
    echo
    echo "Ready: https://$IP"
    echo "It stops by itself after an idle hour or a few hours in total. Stop it sooner with ./scripts/stop.sh"
    exit 0
  fi
  printf '.'
  sleep 5
done
echo
echo "The server is up but the app did not answer yet: https://$IP"
echo "Right after the very first terraform apply, setup takes 30 to 120 minutes."
echo "If your home IP changed, run terraform apply again so it is allowed in."
