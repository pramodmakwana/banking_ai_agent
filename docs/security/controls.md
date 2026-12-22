# Security controls and their evidence

One row per control: where it lives, what stops a bad change, and where the evidence is.
The acceptance record is in [acceptance.md](acceptance.md).

| # | Control | Implementation | Gate | Evidence |
|---|---|---|---|---|
| 1 | SAST | `.semgrep/banking.yml` (project rules, with tests), Semgrep community rules, CodeQL for Python, TypeScript and workflows; `.github/workflows/security.yml` | A project rule finding fails the pull request. CodeQL and community findings go to the Security tab | Security tab, Code scanning |
| 2 | SCA | Dependency review and a Trivy scan of `uv.lock` and `package-lock.json`; `.github/dependabot.yml` with a 7-day cooldown | A fixable HIGH or CRITICAL fails | Security workflow log, Dependabot pull requests |
| 3 | DAST | `scripts/security/staging.sh` starts a throwaway staging stack from the release digests; `scripts/security/dast.sh` runs a signed-in ZAP API scan and a web baseline. Again every Monday (`dast.yml`) | Injection, traversal, XSS or any 5xx fails (`.zap/*.conf`), and the image stays unsigned | `zap-reports` artifact, 90 days |
| 4 | Terraform security | Checkov on `infra/`; exceptions are written next to the resource with a reason | Any unexplained finding fails | `checkov-report` artifact, 90 days |
| 5 | Container security | Digest-pinned multi-stage images, non-root, health checks; `docker-compose.yml` runs them read-only, without capabilities | Trivy: a fixable HIGH or CRITICAL fails; a root user fails | Security workflow log |
| 6 | SBOM | Syft, SPDX JSON, one per image; `.github/workflows/release.yml` | Release stops if it cannot be made | `sbom-*.spdx.json` artifact and an attestation on the image |
| 7 | Signing | Cosign keyless, after staging, the Kubernetes test and the scan passed on the same digest. The signature names the release workflow on `main`, so there is no key to steal | The deployment refuses an unsigned image, on GitHub and again on the server | Signature in GHCR, entry in the public Rekor log |
| 8 | Provenance | GitHub artifact attestations (SLSA provenance) | `gh attestation verify` runs before each deployment | Repository, Actions, Attestations |
| 9 | AWS OIDC | `infra/aws-oidc`: one role, one exact GitHub subject, one-hour credentials. It can start or stop the demo server and run one fixed deployment document | AWS refuses any other repository, branch or environment | CloudTrail `AssumeRoleWithWebIdentity` |
| 10 | Kubernetes | `k8s/base` (restricted pods, default-deny network), RBAC groups without access to secrets, `k8s/admission` | The API server rejects root, privileged, writable, unlimited or undigested pods | Release log, Kubernetes job |
| 11 | Policy-as-code | Rego rules with unit tests in `policy/`, run by `scripts/security/policy.sh` with Conftest | Any violation in Dockerfiles, Compose, workflows, Terraform or Kubernetes fails | Security workflow log |
| 12 | Service handover | `docs/runbooks/` and the acceptance record | A person signs it | [acceptance.md](acceptance.md) |
| 13 | AI-written code | [Policy](ai-coding-policy.md), `.claude/settings.json`, `scripts/security/change_guard.py` | Invented or new packages, hidden characters, unexplained gate changes and a missing declaration fail | Change guard summary on each pull request |
| 14 | MCP and tool permissions | `app/mcp_server.py`: token per user, scope, call limit; `app/tools/manifest.json` | A call outside the scope is refused; a changed tool fails the tests | `tool.denied` in the audit log |
| 15 | Merge and release gate | `.github/rulesets/main.json`; first step of `deploy.yml` | No merge with a red check; no deployment unless CI, Security and Release passed, and only of the tested digests | `release-evidence` artifact, 90 days |
| 16 | HTTPS | `infra/ec2/Caddyfile`, `caddy-start.sh`: a Let's Encrypt certificate for the current IP address, renewed every few days | Port 80 only redirects; the app answers on 443, from chosen addresses | Certificate in the browser |
| 17 | Database least privilege | `backend/app/db/roles.py`, run by the one-shot `migrate` service | Staging fails if the app account could change the audit log | Release log, Staging job |
| 18 | Rollback | `infra/aws-oidc/deploy.sh`; Deploy has a rehearsal switch | An unhealthy release is replaced by the previous one | Deploy log, `/var/log/banking-releases.log` |
| 19 | Metrics | `scripts/security/metrics.py`, every Monday | None, they inform | `pipeline-metrics` artifact, 90 days |

## Exceptions

Every exception is in the repository, next to the thing it excuses.

| Where | What |
|---|---|
| `infra/**/*.tf`, `checkov:skip` comments | Mostly cost: features such as Multi-AZ or customer-managed keys that a demo does not need |
| `infra/ec2/main.tf`, port 80 | Open to everyone: Let's Encrypt has no fixed addresses. It serves only the certificate check and a redirect |
| `.zap/web.conf` | Missing form token: Next.js Server Actions check the Origin header |
| `.trivyignore` | Empty unless a finding is accepted, with an expiry date |

## Limits worth knowing

- One person writes and approves changes, so there is no real separation of duties.
- The demo server is limited to chosen IP addresses and must never hold real data. If Let's Encrypt cannot reach it, it falls back to its own certificate and browsers show a warning.
- The Kubernetes and ECS examples still sign in to the database as its owner.
- `k8s/admission/verify-signatures.yaml` needs Kyverno and has not been tested on a cluster.
- Findings TM-06, TM-09 and TM-10 in the [threat model](threat-model.md) are still open.
