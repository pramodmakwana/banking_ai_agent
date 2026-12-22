# Kubernetes

`k8s/base` is the app, `k8s/overlays/local` adds Postgres, Redis and locally built images for a
test cluster, and `k8s/overlays/release` uses the signed images. Needs Kubernetes 1.30 or newer.

## Try it on your computer (free)

With [kind](https://kind.sigs.k8s.io) and Docker, in Git Bash or WSL:

```bash
docker build -t localhost/banking-ai-agent-backend:local -f backend/Dockerfile .
docker build -t localhost/banking-ai-agent-frontend:local frontend
kind create cluster --name banking
kind load docker-image --name banking localhost/banking-ai-agent-backend:local localhost/banking-ai-agent-frontend:local
bash scripts/security/k8s_test.sh
kubectl -n banking port-forward service/web 3000:3000
kind delete cluster --name banking      # when finished
```

The script creates `banking-secrets` with random values, deploys, and proves that bad pods are refused.

## Secrets

Never committed. On a real cluster, create them from your secret manager:

```bash
kubectl -n banking create secret generic banking-secrets \
  --from-literal=AUTH_SECRET="$(openssl rand -hex 32)" \
  --from-literal=DATABASE_URL='postgresql+psycopg://...'
```

After changing one: `kubectl -n banking rollout restart deployment/api deployment/worker`.

## Release

```bash
cd k8s/overlays/release
kustomize edit set image banking-ai-agent-backend=ghcr.io/pramodmakwana/banking-ai-agent-backend@sha256:...
kustomize edit set image banking-ai-agent-frontend=ghcr.io/pramodmakwana/banking-ai-agent-frontend@sha256:...
kubectl apply -f ../../admission/policies.yaml
kubectl apply -k .
```

Roll back with `kubectl -n banking rollout undo deployment/api` (and `worker`, `web`).

## Who may do what

Bind people to the groups `banking:operators` (look, read logs) and `banking:deployers` (also change
deployments). Neither can read secrets, open a shell in a pod, or change permissions.

## Refused pods

`kubectl -n banking get events` shows the rule that refused it. Fix the pod. Do not remove the
namespace label or edit the policy to get a release out.
