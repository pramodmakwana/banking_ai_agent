#!/usr/bin/env bash
# Stop the demo server. You then pay only for its disk (about USD 3 a month).
source "$(dirname "$0")/common.sh"

echo "Stopping $INSTANCE_ID in $REGION ..."
aws_text ec2 stop-instances --instance-ids "$INSTANCE_ID" > /dev/null
aws --region "$REGION" ec2 wait instance-stopped --instance-ids "$INSTANCE_ID"
echo "Stopped. Compute charges have ended."
