# Backup and restore

The demo server has no automatic backups: its data is synthetic and `python -m app.seed` recreates
it. The ECS setup uses RDS automated backups. Take a manual backup before a risky change.

## Back up

```bash
mkdir -p /root/backups
stamp=$(date +%F-%H%M)
dc exec -T postgres pg_dump -U bank -d bank -Fc > /root/backups/bank-$stamp.dump
dc exec -T backend tar -C /data/documents -cf - . > /root/backups/documents-$stamp.tar
sha256sum /root/backups/*-$stamp.* > /root/backups/$stamp.sha256
```

## Test the backup without touching live data

```bash
dc exec -T postgres createdb -U bank restore_test
dc exec -T postgres pg_restore -U bank -d restore_test --exit-on-error < /root/backups/bank-<stamp>.dump
dc exec -T postgres psql -U bank -d restore_test -c "SELECT (SELECT count(*) FROM cases) AS cases, (SELECT count(*) FROM audit_log) AS audit_rows"
dc exec -T postgres dropdb -U bank restore_test
```

## Restore for real

This replaces the live database. Take a fresh backup first, even of broken data.

```bash
sha256sum -c /root/backups/<stamp>.sha256
dc stop backend worker
dc exec -T postgres dropdb -U bank --force bank
dc exec -T postgres createdb -U bank bank
dc exec -T postgres pg_restore -U bank -d bank --exit-on-error < /root/backups/bank-<stamp>.dump
dc up -d --no-build backend worker
dc exec -T backend tar -C /data/documents -xf - < /root/backups/documents-<stamp>.tar
```

Then sign in, open a case with a document, and check that the audit log has its old rows.
