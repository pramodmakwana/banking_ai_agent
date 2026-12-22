#!/usr/bin/env bash
# Deploys the local overlay to the current kubectl context, then tries pods that break one
# rule each. Every one must be rejected. Meant for kind or Docker Desktop.
set -euo pipefail

context="$(kubectl config current-context)"
case "$context" in
  kind-*|docker-desktop|minikube) ;;
  *) echo "Refusing to touch $context: this is for local clusters only." >&2; exit 2 ;;
esac

kubectl apply -f k8s/admission/policies.yaml
kubectl apply -f k8s/base/namespace.yaml
if ! kubectl -n banking get secret banking-secrets > /dev/null 2>&1; then
  password="$(openssl rand -hex 16)"
  kubectl -n banking create secret generic banking-secrets \
    --from-literal=AUTH_SECRET="$(openssl rand -hex 32)" \
    --from-literal=POSTGRES_PASSWORD="$password" \
    --from-literal=DATABASE_URL="postgresql+psycopg://bank:$password@postgres:5432/bank"
fi
kubectl apply -k k8s/overlays/local
for app in postgres redis api worker web; do
  kubectl -n banking rollout status "deployment/$app" --timeout=240s
done

failed=0
# expect <accepted|rejected> <name> <pod spec changes as a JSON patch>
expect() {
  local result=rejected
  if kubectl patch --local -o json --type json -p "$3" -f - <<'POD' | kubectl create --dry-run=server -f - > /dev/null 2>&1; then result=accepted; fi
apiVersion: v1
kind: Pod
metadata: { name: probe, namespace: banking }
spec:
  automountServiceAccountToken: false
  securityContext: { runAsNonRoot: true, runAsUser: 1000, seccompProfile: { type: RuntimeDefault } }
  containers:
    - name: c
      image: localhost/banking-ai-agent-frontend:local
      resources: { limits: { memory: 64Mi } }
      securityContext: { allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: { drop: [ALL] } }
POD
  if [ "$result" = "$1" ]; then echo "ok    $2: $result"; else echo "FAIL  $2: $result, expected $1"; failed=1; fi
}
c=/spec/containers/0
expect accepted "a compliant pod" '[]'
expect rejected "runs as root" '[{"op":"replace","path":"/spec/securityContext","value":{"runAsUser":0}}]'
expect rejected "privileged" "[{\"op\":\"add\",\"path\":\"$c/securityContext/privileged\",\"value\":true}]"
expect rejected "writable root filesystem" "[{\"op\":\"replace\",\"path\":\"$c/securityContext/readOnlyRootFilesystem\",\"value\":false}]"
expect rejected "no memory limit" "[{\"op\":\"remove\",\"path\":\"$c/resources\"}]"
expect rejected "service account token" '[{"op":"remove","path":"/spec/automountServiceAccountToken"}]'
expect rejected "unknown image" "[{\"op\":\"replace\",\"path\":\"$c/image\",\"value\":\"nginx:latest\"}]"
expect rejected "release image by tag" "[{\"op\":\"replace\",\"path\":\"$c/image\",\"value\":\"ghcr.io/pramodmakwana/banking-ai-agent-backend:v1\"}]"
expect rejected "host folder" '[{"op":"add","path":"/spec/volumes","value":[{"name":"h","hostPath":{"path":"/"}}]}]'

can() { kubectl auth can-i "$2" "$3" -n banking --as test --as-group "banking:$1" 2> /dev/null || true; }
rbac() {
  local got; got="$(can "$1" "$2" "$3")"
  if [ "$got" = "$4" ]; then echo "ok    $1 $2 $3: $got"; else echo "FAIL  $1 $2 $3: $got, expected $4"; failed=1; fi
}
rbac operators get pods yes
rbac operators get secrets no
rbac operators create pods/exec no
rbac deployers patch deployments yes
rbac deployers get secrets no
rbac deployers create rolebindings no
exit "$failed"
