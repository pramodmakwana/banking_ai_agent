# Developer security playbook

What to do when a check stops you, and how to stay out of its way.

## Normal day

```bash
git checkout -b my-change
cd backend && uv run ruff check . && uv run mypy app evals && uv run pytest
cd ../frontend && npm run lint && npm run typecheck && npm run build
git push -u origin my-change          # then open a pull request
```

Pull request checks take about 3 minutes. Merge when all are green. `main` then builds the
images once, tests those exact images in staging and signs them (about 20 minutes), and a person
starts Deploy.

## A check is red

| Check | Usual cause | What to do |
|---|---|---|
| Change guard | No declaration, a new package, or a changed gate | Edit the description; it runs again by itself. For a package, confirm the name in the registry |
| SAST (Semgrep) | A project rule matched | The message says what to use instead |
| CodeQL | Data from a user reaches something dangerous | Follow the path in the alert. Validate at the edge, close to the input |
| SCA, Container scan | A known vulnerability with a fix | Update that package. See [triage](../runbooks/vulnerability-triage.md) |
| Terraform scan and policy gate | A setting breaks a rule in `policy/` | Fix it, or skip with a reason next to the resource |
| Evaluation gate | The agent got worse | Compare the run in the Evaluation Studio. Do not lower the threshold |
| Secret scan | Something looks like a key | If it is real, **rotate it first** ([rotation](../runbooks/secret-rotation.md)) |
| Release, Staging job | ZAP got through | Download `zap-reports`, repeat the request, fix it, add a test |

**It is a false positive?** Say so next to the finding, with a reason, as narrowly as possible: one
line or one URL, never the whole rule. If a rule is wrong three times, change the rule.

**A dependency update is red?** Do not merge it. Close it, or wait for the update that makes it work.

## Common tasks

- **Add an endpoint:** put it on a router with a sign-in dependency, limit every text field, add a test
  that it returns 401 without a token.
- **Add an agent tool:** choose `read` or `write` honestly; writes only create proposals. Then run
  `uv run python -m app.tools.manifest --write` and explain the change in the pull request.
- **Use the MCP server over HTTP:** issue a one-hour token with the smallest scope:
  `uv run python -m app.mcp_server --issue-token you@northbridge.example --scopes tools:read`.
- **Use an AI assistant:** read [the policy](ai-coding-policy.md) first. It fits on two pages.
- **Add a dependency:** prefer one that is already in the lock file, or a few lines of our own code.

## Pipeline metrics

`Metrics` runs every Monday and writes these to its summary page.

| Metric | What it tells you | Act when |
|---|---|---|
| Merged before every check was green | Whether the gates are real | above 0 |
| Commits on main with every gate green | Whether people can trust `main` | below 95% |
| Median time to repair a red main | How fast we recover | above 1 hour |
| Median wait for all checks | What security costs developers | above 10 minutes |
| Passed, per workflow | Which gate is noisy or often hit | below 80% |

The first measurement, on 22 December 2026, covers the days when the gates were built:

| Metric | Value |
|---|---|
| Median wait for all checks | 3 minutes |
| Merged before every check was green | 3 of 10 |
| Commits on main with every gate green | 10 of 13 |
| Median time to repair a red main | 14 minutes |

One of those three merges was a TypeScript update that broke `main`. The checks had caught it, but
nothing stopped the merge. That is why the ruleset in `.github/rulesets/main.json` exists.
