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
  mcpclient --> mcp --> tools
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
| TM-07 | The application's database user is a superuser and could switch off the audit trigger | T, R | - | 6 high | Open |
| TM-08 | The MCP server in HTTP mode has no authentication | S, E | Excessive agency | 6 high | Open. Use the default stdio mode only |
| TM-09 | Instructions hidden in a customer document steer an agent; the detector knows only some English phrases | T | Prompt injection | 4 medium | Open. Write actions still need human approval |
| TM-10 | Unlimited uploads and agent runs fill the disk or the queue | D | Unbounded consumption | 4 medium | Open |
| TM-11 | A hijacked action, image or package enters the build | T | Supply chain | 6 high | **Fixed in code.** Pinned digests, scans, signing. Branch protection has to be switched on in GitHub |

Fixes are covered by `backend/tests/test_security_hardening.py`. The account limit in TM-05
means an attacker can lock a known account name for 15 minutes; that is accepted for a demo.

## Controls that already worked

- Write tools run only with an approved action: `backend/app/tools/executor.py`, `backend/app/review/service.py`.
- Generated SQL is read-only and limited to allowed tables: `backend/app/analytics/sql.py`.
- Personal data is removed before calls to outside model providers: `backend/app/security/pii.py`.
- The audit log refuses updates and deletes through a database trigger.
