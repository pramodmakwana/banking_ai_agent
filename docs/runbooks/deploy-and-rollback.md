# Deploy and roll back

## How a change reaches the server

1. A pull request passes CI and Security, then is merged to `main`.
2. **Release** builds each image once. A temporary staging stack (attacked by ZAP) and a temporary
   Kubernetes cluster run exactly those digests. Only then it writes the SBOMs, scans the images,
   signs the digests and records provenance. It takes about 20 minutes.
3. A person starts **Deploy** in the Actions tab. It checks signature and provenance, signs in to
   AWS with OIDC, starts the server if it is stopped, and runs `infra/aws-oidc/deploy.sh` there.
   Nothing is rebuilt: production gets the digests that were tested.
4. The server checks the signatures again and that the commit is on `main`, then deploys.
5. If the app is not healthy within 5 minutes it goes back to the previous release by itself.

Check that Release has finished for the commit before you start Deploy.

## Check a release by hand

```bash
IMAGE=ghcr.io/pramodmakwana/banking-ai-agent-backend@sha256:...   # from the Release summary
cosign verify "$IMAGE" \
  --certificate-identity https://github.com/pramodmakwana/banking_ai_agent/.github/workflows/release.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
gh attestation verify "oci://$IMAGE" --repo pramodmakwana/banking_ai_agent
```

## Rehearse a rollback

In Actions, **Deploy**, **Run workflow**, tick the rehearsal box. The server installs the new
release, stops its API on purpose, notices that it is unhealthy and brings the previous release
back. The run is green only if the previous release answers again. The app is down for about a
minute or two. Run Deploy again without the tick to install the release for real.

## Roll back

**Best:** `git revert` the bad commit, merge it, wait for Release, run Deploy. History stays honest.

**Fast**, on the server, to the release before this one:

```bash
cat /var/log/banking-releases.log          # time, commit and digests of each good release
git checkout --detach <previous commit>
cp .env.release.previous .env.release
# only if that commit is 9a4d210 or older: dc exec postgres psql -U bank -d bank -c "ALTER ROLE bank PASSWORD 'bank'"
dc up -d --no-build
curl -f http://127.0.0.1:8000/health
```

Rolling back does not undo database migrations. If the bad release added one, restore the backup
taken before it ([backup-and-restore.md](backup-and-restore.md)).

## When Deploy fails

| Message | Meaning |
|---|---|
| `no matching signatures` or image not found | Release has not finished, or failed, for this commit. An image that fails staging, Kubernetes or the scan is never signed |
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The job is not in the `production` environment, or `github_subject` in `infra/aws-oidc` does not match this repository |
| `No server named ...` | `terraform apply` in `infra/ec2` has not been run in that region |
| `First-boot setup has not finished` | Wait; follow `/var/log/banking-setup.log` |
| `denied` when the server pulls | The two packages on GitHub are still private |
