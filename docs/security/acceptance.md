# Acceptance record

Filled in when the service is handed over to whoever operates it. A control is accepted when a
person has seen the evidence, not when the code exists.

## 1. Checked before handover (22 December 2026, on a development machine)

| Check | Result |
|---|---|
| Backend tests, type check, lint | pass |
| Frontend lint, type check, build | pass |
| Semgrep project rules | 8 of 8 rule tests pass, 0 findings |
| `npm audit` (production) and `pip-audit` | 0 known vulnerabilities |
| Checkov on all Terraform | 187 passed, 0 failed, 35 skipped with a written reason |
| Conftest | 20 of 20 rule tests pass, all configuration passes |
| zizmor and actionlint on the workflows | 0 findings |
| gitleaks on the git history | 0 leaks |
| ZAP on the running stack | 0 failures: 114 API rules and 58 web rules pass, 3 low-value web warnings, 1 rule ignored with a reason |
| Kubernetes admission and RBAC on a real API server | 15 of 15 checks as expected |
| Hardened Compose stack | sign-in, an agent run, and a backup and test restore all work |

## 2. To check on GitHub and AWS

These could not run on a development machine. Paste a link to the run as evidence.

| # | Check | How | Evidence | Date |
|---|---|---|---|---|
| 1 | CI and Security pass on `main` | Actions tab | | |
| 2 | CodeQL and Semgrep results are visible and triaged | Security tab, Code scanning | | |
| 3 | ZAP passes on the release images | Actions, Release, Staging job | | |
| 4 | Kubernetes test passes with the release images | Actions, Release, Kubernetes job | | |
| 5 | Both images have a signature, provenance and an SBOM | Release summary; commands in [deploy-and-rollback.md](../runbooks/deploy-and-rollback.md) | | |
| 6 | A failing check blocks a merge | Open a test pull request that adds `eval(x)` in the backend | | |
| 7 | Deployment works with no AWS key stored in GitHub | Actions, Deploy; Settings, Secrets is empty | | |
| 8 | Only `main` can deploy | Start Deploy from another branch: the job is skipped or refused | | |
| 9 | Rollback works | Follow the runbook once on the demo server | | |
| 10 | Backup restores | Follow the runbook once on the demo server | | |

## 3. Open risks accepted at handover

TM-06, TM-07, TM-09 and TM-10 in the [threat model](threat-model.md).

## 4. Sign-off

| Role | Name | Date | Accepted |
|---|---|---|---|
| Delivery | | | |
| Service operations | | | |
| Security | | | |
