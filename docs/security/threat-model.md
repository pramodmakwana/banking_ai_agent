# STRIDE threat model

- **System:** Banking onboarding AI agent
- **Assessed:** 21 December 2026, on commit `c6439ec`; fixes added 22 December 2026
- **Review again:** when a tool, model provider, public endpoint or user role is added

All data is synthetic. Threats are rated as if it were real customer data.
Risk = impact (1 to 3) x likelihood (1 to 3). 6 or 9 is high, 3 or 4 is medium, 1 or 2 is low.
The AI column uses the OWASP Top 10 for LLM Applications where an entry applies.

## Trust boundaries

```mermaid
flowchart LR
  user([Analyst or compliance])
  customer([Customer documents, untrusted])
  mcpclient([MCP client])
  gh([GitHub Actions])
  subgraph B1[Browser to server]
    web[Next.js web app]
  end
  subgraph B2[Application]
    api[FastAPI]
    worker[Celery worker and agents]
    tools[Tool executor]
    mcp[MCP server]
  end
  subgraph B3[Data]
    db[(Postgres and audit log)]
    files[(Document storage)]
    redis[(Redis queue)]
  end
  subgraph B4[Bank systems, mocked]
    bank[CRM, core banking, sanctions]
  end
  subgraph B5[Model providers]
    llm[Ollama, or OpenAI and Claude]
  end
  user --> web --> api
  customer --> web
  api --> db
  api --> files
  api --> redis --> worker
  worker --> llm
  worker --> tools --> bank
  worker --> db
  mcpclient -- token --> mcp --> tools
  gh -- signed images, OIDC --> B2
```

## Threats

| ID | Threat | STRIDE | AI | Risk | Status |
|---|---|---|---|---|---|
| TM-01 | Anyone who reaches the API port changes a customer's KYC status through `/mock/*` without signing in | S, T, E | - | 6 high | **Fixed.** Every `/mock` route needs a service token (`app/mock_systems/service.py`) |
| TM-02 | The default `AUTH_SECRET` is public, so anyone can forge an admin session | S, E | - | 6 high | **Fixed.** Outside `dev` the app will not start with the default or a short secret (`app/core/config.py`) |
| TM-03 | An analyst turns off sanctions screening in the run settings | T, E | Excessive agency | 6 high | **Fixed.** Reviewers may change only an allow-list of settings (`app/agent/factory.py`) |
| TM-04 | An upload named `../../x` writes outside the document folder | T | - | 4 medium | **Fixed.** Names are cleaned and the final path is checked (`app/documents`) |
| TM-05 | Unlimited password guessing that leaves no trace | S, R | - | 6 high | **Fixed.** 10 failures in 15 minutes lock that account name, and each one is audited |
| TM-06 | A created case is audited as "system", so nobody knows who made it | R | - | 4 medium | Open |
| TM-07 | The application's database user is a superuser and could switch off the audit trigger | T, R | - | 6 high | **Fixed on Compose and the AWS server.** The app signs in as `bank_app`, which can only read and add audit entries; the superuser has no network sign-in (`app/db/roles.py`). The Kubernetes and ECS examples still use the owner account |
| TM-08 | The MCP server in HTTP mode has no authentication | S, E | Excessive agency | 6 high | **Fixed.** One-hour tokens per user with read or propose scope, a call limit and audit (`app/mcp_server.py`) |
| TM-09 | Instructions hidden in a customer document steer an agent; the detector knows only some English phrases | T | Prompt injection | 4 medium | Open. Write actions still need human approval |
| TM-10 | Unlimited uploads and agent runs fill the disk or the queue | D | Unbounded consumption | 4 medium | Open |
| TM-11 | A hijacked action, image or package enters the build | T | Supply chain | 6 high | **Fixed.** Pinned digests, scans, signing. The ruleset in `.github/rulesets/main.json` is active on `main` |

### AI-assisted development and the pipeline

| ID | Threat | STRIDE | AI | Risk | Status |
|---|---|---|---|---|---|
| TM-12 | A coding assistant adds an invented package name that an attacker has registered | T | Supply chain | 6 high | **Fixed.** `scripts/security/change_guard.py` refuses unknown and new packages |
| TM-13 | Hidden text in an issue, document or rules file steers a coding assistant | T, E | Prompt injection | 6 high | **Reduced.** Invisible characters are refused, risky actions need a person. Visible text can still persuade |
| TM-14 | An assistant removes a test or silences a scanner to get to green | T, R | - | 6 high | **Fixed.** Such a change needs a written reason in the pull request |
| TM-15 | An assistant sends secrets or personal data to its provider | I | Sensitive information disclosure | 6 high | **Reduced.** Secret files are blocked in `.claude/settings.json`; other assistants need the same by hand |
| TM-16 | A changed tool description redirects an agent (tool poisoning) | T, E | Supply chain | 4 medium | **Fixed.** `app/tools/manifest.json` holds a reviewed hash of every tool |
| TM-17 | A pull request changes its own checks | T, E | - | 6 high | **Reduced.** The guard runs from the base branch and flags gate files. With one maintainer nobody else reviews them |
| TM-18 | A stolen pipeline credential is used to deploy | S, E | - | 6 high | **Fixed.** No stored cloud key; the AWS role accepts one repository and environment, for one hour |

Fixes are covered by `backend/tests/test_security_hardening.py`, `backend/tests/test_mcp_security.py`,
`backend/tests/test_db_roles.py` and `scripts/security/test_change_guard.py`. The account limit in TM-05
means an attacker can lock a known account name for 15 minutes; that is accepted for a demo.

## Controls that already worked

- Write tools run only with an approved action: `backend/app/tools/executor.py`, `backend/app/review/service.py`.
- Generated SQL is read-only and limited to allowed tables: `backend/app/analytics/sql.py`.
- Personal data is removed before calls to outside model providers: `backend/app/security/pii.py`.
- The audit log refuses updates and deletes through a database trigger.
