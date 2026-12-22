#!/usr/bin/env bash
# Policy-as-code gate: the Rego rules in policy/ against everything we deploy.
# Needs conftest (https://www.conftest.dev) and kubectl.
set -euo pipefail
conftest verify --policy policy
conftest test --policy policy --namespace dockerfile --parser dockerfile backend/Dockerfile frontend/Dockerfile
conftest test --policy policy --namespace compose docker-compose.yml
conftest test --policy policy --namespace workflows .github/workflows/*.yml
conftest test --policy policy --namespace terraform --parser hcl2 infra/terraform/aws/*.tf infra/ec2/*.tf infra/aws-oidc/*.tf
for overlay in local release; do
  kubectl kustomize "k8s/overlays/$overlay" | conftest test --policy policy --namespace kubernetes --parser yaml -
done
