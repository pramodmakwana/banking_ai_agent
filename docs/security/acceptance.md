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

## 2. Checked on GitHub and AWS

Only results that happened, each with a link to its run. Unless noted, for commit `9a4d210`
(pull request 18). An empty row has not been done yet.

| # | Check | Evidence | Date |
|---|---|---|---|
| 1 | CI passes on `main` | [CI run](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254683) | 22 Dec 2026 |
| 2 | Security scans pass on `main` | [Security run](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254676) | 22 Dec 2026 |
| 3 | Each image is built once | [Release run](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254925): backend `sha256:bceba74a09fa...`, frontend `sha256:23379bc8629b...` in every later step | 22 Dec 2026 |
| 4 | ZAP finds no failure on those images | [Staging job](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254925/job/157360854301): API 118 passed, 2 warnings; web 62 passed, 5 warnings; 0 failures | 22 Dec 2026 |
| 5 | Kubernetes accepts a safe pod, rejects 8 unsafe ones, and limits the roles | [Kubernetes job](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254925/job/157360854198): 15 of 15 checks | 22 Dec 2026 |
| 6 | Both images have an SBOM, a scan, a signature and provenance | [Backend job](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254925/job/157362998168), [frontend job](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50972254925/job/157362998049) | 22 Dec 2026 |
| 7 | Deployment works with short-lived AWS credentials, and the server checks the signatures | [Deploy run](https://github.com/pramodmakwana/banking_ai_agent/actions/runs/50974852879), artifact `release-evidence` | 22 Dec 2026 |
| 8 | `main` is protected | [Ruleset](https://github.com/pramodmakwana/banking_ai_agent/rules/30189758): pull request and 16 checks required, no bypass | 22 Dec 2026 |
| 9 | The 18 demo cases on the server get the expected decision | Output of `app.seed --investigate --rules`: 14 of 14 recorded results correct, the first four were not recorded | 22 Dec 2026 |
| 10 | An insecure pull request cannot be merged | | |
| 11 | The server recovers from an unsuccessful deployment | | |
| 12 | The live server uses HTTPS with a trusted certificate | | |
| 13 | The app's database account cannot change the audit log | | |
| 14 | CodeQL and Semgrep results are reviewed (Security tab) | | |
| 15 | Only `main` can deploy: start Deploy from another branch, the job is skipped or refused | | |
| 16 | A backup restores on the server ([runbook](../runbooks/backup-and-restore.md)) | | |

What went wrong on the way, because that is evidence too:

- [Pull request 16](https://github.com/pramodmakwana/banking_ai_agent/pull/16): the backend tests failed because they left database connections open. Fixed before the merge.
- [Pull request 17](https://github.com/pramodmakwana/banking_ai_agent/pull/17) was merged while the change guard was red, before the ruleset existed. The ruleset now prevents that.
- The first Deploy attempt stopped because `AWS_REGION` was missing in the `production` environment. The second attempt succeeded.

## 3. Open risks accepted at handover

TM-06, TM-09 and TM-10 in the [threat model](threat-model.md).

## 4. Sign-off

| Role | Name | Date | Accepted |
|---|---|---|---|
| Delivery | | | |
| Service operations | | | |
| Security | | | |
