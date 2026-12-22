# Incident response

Severity: **1** personal data exposed, forged approvals or stolen credentials. **2** a control failed
but nothing was lost. **3** suspicious, unconfirmed. For severity 1 start within the hour.

## 1. Contain

Choose the smallest step that stops the harm.

| Problem | Step |
|---|---|
| Agents misbehave | `dc stop worker` (people can still read cases) |
| One account is abused | `dc exec postgres psql -U bank -d bank -c "UPDATE users SET is_active = false WHERE email = '...'"` (works at once, even for open sessions) |
| Session secret leaked | Rotate `AUTH_SECRET` ([secret-rotation.md](secret-rotation.md)); everyone is signed out |
| The whole service | Stop the server: `bash infra/ec2/scripts/stop.sh`. The disk, and so the evidence, is kept |
| GitHub or the pipeline | Disable the Deploy workflow; delete the IAM role `banking-ai-agent-github-deploy` |

Do not run `terraform destroy` or `docker compose down -v`: both delete evidence.

## 2. Preserve evidence

```bash
mkdir -p /root/incident && cd /opt/banking_ai_agent
dc logs --no-color --timestamps > /root/incident/services.log
dc exec -T postgres psql -U bank -d bank -c "\copy (SELECT * FROM audit_log ORDER BY id) TO STDOUT CSV HEADER" > /root/incident/audit.csv
cp /var/log/banking-releases.log /root/incident/
sha256sum /root/incident/* > /root/incident/SHA256SUMS
```

## 3. Investigate

```sql
-- Failed sign-ins by hour
SELECT date_trunc('hour', ts) AS hour, count(*) FROM audit_log WHERE event_type = 'user.login_failed' GROUP BY 1 ORDER BY 1;
-- Everything one user did
SELECT ts, event_type, case_id, payload FROM audit_log WHERE actor_id = '<user id>' ORDER BY id;
-- The full story of one case
SELECT ts, actor_type, actor_id, event_type, payload FROM audit_log WHERE case_id = '<case id>' ORDER BY id;
-- Gaps in the numbering: a rolled back write leaves one, a deleted row does too
SELECT id, id - lag(id) OVER (ORDER BY id) AS step FROM audit_log ORDER BY step DESC NULLS LAST LIMIT 5;
```

Also check: CloudTrail (`AssumeRoleWithWebIdentity`, `SendCommand`), the GitHub audit log and
workflow runs.

## 4. Recover and learn

1. Fix the cause through a pull request, with a test that fails without the fix.
2. Deploy, switch accounts and the worker back on, watch for a day.
3. Write one page within a week: timeline, cause, what detected it, what would have detected it
   sooner. Add the threat to [the threat model](../security/threat-model.md).

With real personal data, the GDPR gives 72 hours from becoming aware to notify the regulator (in
Ireland, the Data Protection Commission) unless a risk to people is unlikely. This demo holds synthetic data only.
