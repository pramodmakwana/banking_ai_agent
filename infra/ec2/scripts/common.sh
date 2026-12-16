# Shared by start.sh, stop.sh and status.sh. Works in Git Bash on Windows, macOS and Linux.
# Override with: NAME=... AWS_REGION=... ./scripts/start.sh
set -euo pipefail
NAME="${NAME:-banking-ai-agent}"
REGION="${AWS_REGION:-$(aws configure get region 2>/dev/null | tr -d '\r')}"
REGION="${REGION:-eu-west-1}"

aws_text() { aws --region "$REGION" --output text "$@" | tr -d '\r'; }

INSTANCE_ID="$(aws_text ec2 describe-instances \
  --filters "Name=tag:Name,Values=$NAME" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].InstanceId')"
if [ -z "$INSTANCE_ID" ] || [ "$INSTANCE_ID" = "None" ]; then
  echo "No server named $NAME in $REGION. Did terraform apply finish?" >&2
  exit 1
fi

state() { aws_text ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].State.Name'; }
public_ip() { aws_text ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].PublicIpAddress'; }
