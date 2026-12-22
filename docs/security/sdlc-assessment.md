# SDLC security assessment

- **System:** Banking onboarding AI agent
- **Framework:** NIST SP 800-218, Secure Software Development Framework (SSDF) 1.1
- **Before:** commit `c6439ec`, 21 December 2026. **After:** the work of 22 December 2026
- **Method:** self-assessment from code, settings and workflow runs. No independent review yet

## Summary

The application was already well designed: approved actions only, redaction, evaluation gates. The
delivery pipeline was not. Images were unsigned, dependencies unscanned, and nothing stopped a red
pull request. The average score went from 0.8 to 2.2 out of 3. The weakest areas now are those that need a second
person: independent review, and following up findings over time.

| Score | Meaning |
|---|---|
| 0 | Not done |
| 1 | By hand or in part, nothing enforces it |
| 2 | Enforced automatically, with gaps |
| 3 | Enforced, and leaves evidence an auditor can check |

| Practice | Before | After | Evidence now | Remaining gap |
|---|---|---|---|---|
| PO.1 Security requirements | 2 | 2 | SEC requirement IDs in code and tests; `CLAUDE.md` | No traceability report |
| PO.2 Roles and responsibilities | 0 | 1 | `SECURITY.md`, `CODEOWNERS`, runbooks | One person holds every role |
| PO.3 Supporting toolchains | 1 | 3 | `.github/workflows/`, pinned by commit | |
| PO.4 Criteria for security checks | 2 | 3 | Thresholds in `evals/`, `policy/`, `.zap/`; `change_guard.py` | |
| PO.5 Secure development environments | 1 | 2 | Short-lived AWS credentials; `.claude/settings.json` | Laptop settings are not managed |
| PS.1 Protect code from tampering | 0 | 2 | `.github/rulesets/main.json`, active on `main` | No signed commits |
| PS.2 Verify release integrity | 0 | 3 | Cosign signature, checked before every deployment | |
| PS.3 Archive each release | 0 | 2 | Image, SBOM and provenance per commit; `release-evidence` | Reports expire after 90 days |
| PW.1 Design to mitigate risk | 1 | 2 | [Threat model](threat-model.md), decision records | Reviewed only by its author |
| PW.2 Review the design | 0 | 1 | Self-review against the requirements | Needs an independent reviewer |
| PW.4 Reuse well-secured software | 1 | 3 | Lock files, dependency review, age check for new packages | |
| PW.5 Secure coding practices | 2 | 3 | ruff, mypy, Semgrep project rules, [AI policy](ai-coding-policy.md) | |
| PW.6 Secure build configuration | 0 | 2 | Non-root, digest-pinned images, scanned | Builds are not bit-for-bit reproducible |
| PW.7 Review and analyse code | 1 | 2 | CodeQL, Semgrep, change guard | No second human reviewer |
| PW.8 Test executable code | 2 | 3 | Backend tests, evaluation gate, ZAP | |
| PW.9 Secure defaults | 0 | 2 | The app refuses a weak secret; ports on localhost; HTTPS and a limited database account on the server | Kubernetes and ECS examples use the owner account |
| RV.1 Find vulnerabilities continuously | 1 | 2 | Weekly scans, Dependabot | No alerting outside GitHub |
| RV.2 Prioritise and fix | 1 | 2 | [Triage times](../runbooks/vulnerability-triage.md), TM list with status | No history yet that shows the times are met |
| RV.3 Find root causes | 1 | 1 | Incident runbook; the red-main case in the [playbook](developer-playbook.md) | Not done for every incident |

## Target state for the next three months

| Goal | Measure |
|---|---|
| No merge without green checks | Metric "Merged before every check was green" stays at 0 |
| `main` can always be released | At least 95% of commits fully green |
| Known risks closed | TM-06, TM-09 and TM-10 fixed or accepted with a date |
| A second pair of eyes | One independent review of the design and the threat model |
