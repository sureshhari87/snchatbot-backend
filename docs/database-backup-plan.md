# Database Backup And Export Plan

Use this plan before real customers use the chatbot, before every production migration, and before every release that changes models or Alembic migrations.

This guide does not authorize a database connection, backup, restore, migration,
service activation or production change. Each hosted operation needs explicit
approval for the exact source, destination and allowed actions. Verify the source
project/branch, hostname, database, role, release SHA and Alembic revision privately.
The restore target must be a new empty isolated database or disposable local
cluster, not production or an existing shared staging database. A target name or
successful connection alone is not sufficient verification.

## Goals

- Prevent customer data loss during deploys, migrations, or provider incidents.
- Keep a restorable copy before every production schema change.
- Make restore testing part of launch readiness, not an emergency-only task.
- Keep database dumps out of Git and local chat history.

## What Must Be Backed Up

Production database:

- users
- auth and refresh token audit rows
- email verification and password reset token rows
- products, categories, featured items, collections
- chat sessions, messages, analytics, feedback
- wishlist and save-for-later items
- callback, appointment, custom order, complaint, and order support rows
- addresses and notification settings
- external integration audit events
- orders, payments, reservations, rewards, referrals, coupons/vouchers and savings
- immutable financial postings and durable webhook receipts, jobs, attempts and leases

Also keep a copy of:

- the Git commit SHA deployed at the time of backup
- the Alembic revision at the time of backup
- Hugging Face variable names used for the deployment, without secret values

## Backup Schedule

Before first real customer:

- Review the exact approved release/revision, not a moving migration head.
- Obtain a fresh encrypted backup and verify a complete isolated restore with
  external channels and financial/event processing disabled.

Before every production release:

- Create a pre-release backup.
- Record the privately verified source revision and release SHA.
- Run only separately approved bounded checks after an approved deployment.
- Keep the backup until the next release has been stable for at least 7 days.

Ongoing production:

- Daily automated backup through the database provider.
- Weekly manual export using this repo's backup script.
- Monthly restore drill into a non-production database.

These are proposed operating targets, not enabled provider features or schedules.
Confirm actual plan support, acceptable data-loss/recovery windows, ownership,
retention and cost separately. No paid feature, scheduler or service is activated
by this plan. Local synthetic rehearsals do not require paid hosting.

Suggested retention:

- Daily backups: 14 days.
- Weekly backups: 8 weeks.
- Monthly backups: 6 months.
- Pre-migration backups: keep at least 30 days, longer for major schema changes.

## Local SQLite Backup

Use only for development or temporary MVP data.

Windows CMD:

```cmd
set DATABASE_URL=sqlite:///./jewellery.db
python scripts\backup_database.py --label pre-customer-launch
```

Output goes to:

```text
backups\
```

The backup script also creates a `.manifest.json` file with timestamp, source, type, and backup size.

## Production Postgres Backup

Use compatible PostgreSQL client tools under a separately reviewed private
operator procedure. Enter the connection details only in its hidden prompt or
approved credential store. Never place passwords/URLs in command arguments or
shell assignments, and do not rely on shell-history filtering to remove them.

The generic `scripts/backup_database.py` creates a custom-format `.dump` and a
manifest. It keeps PostgreSQL credentials out of child command arguments, but
does not verify an environment allowlist, approve a target, encrypt its output or
perform a restore. Do not run it with an inherited/unverified `DATABASE_URL` or
supply a secret-bearing `--database-url` command argument. A reviewed private
wrapper must enforce the approved source and protected input/output handling.

This help command performs no backup:

```powershell
python scripts/backup_database.py --help
```

Protect the archive with the established encrypted recovery procedure. Keep
recovery phrases/private keys separate. Verify the encrypted copy in a new
approved recovery directory without modifying unrelated external-drive files.
Keep private archives/settings out of Git and Docker build context. A non-empty
partial dump after failure is not success; stop and preserve safe evidence.

New manifests contain a non-executable `restore_command` notice and
`restore_target_policy=new-empty-isolated-database`. Older manifests may contain
a destructive template. Treat manifests as evidence, not execution authority;
never copy an old restore hint or alter historical records to authorize a retry.

## Restore Drill

Never test restore against production.

Use a new empty isolated destination verified independently before any restore
write. A disposable local cluster is sufficient for a synthetic rehearsal;
creation of a hosted database or paid resource requires separate approval.
Review archive trust and tool compatibility: restoring an archive executes its
database definitions, and a single-database dump does not include all cluster
roles or external service secrets.

Review the case-specific restore command privately only after target approval.
Do not add clean/recreate flags or overwrite an existing database to make it
succeed. Clean-mode restore drops destination objects. No generic runnable
restore command is provided here. Stop on any failure without automatic retry,
downgrade, migration, cleanup of unknown paths or restoration over another target.

Keep startup migrations, workers, monitors, Firebase/Firestore/Functions,
email/SMS/FCM, LLM and all provider calls disabled. Restored pending jobs must not
be processed. Any local application check needs a separately reviewed isolated
configuration with outbound channels blocked, not inherited production settings.

Minimum restore checks:

- Full restore exit status is successful, not merely archive-list output.
- Expected source Alembic revision, schema, counts and constraints are preserved.
- Customer, financial/reservation and webhook receipt/job relationships match
  the same snapshot; do not print private rows or balances as evidence.
- Only separately approved loopback checks run with providers disabled.
- Owned temporary processes/clusters stop and cleanup is verified; path and
  ownership checks precede any deletion, preserving failed-attempt evidence.

A restore-verified synthetic archive is tooling evidence, not a current live-data
backup or production disaster-recovery acceptance. Review writes after the
snapshot before any rollback: restoring older data can discard newer orders,
financial postings or queued receipts. Preserve the queue and follow the
[release runbook](release-runbook.md); prefer an approved forward fix where needed.

## Provider Snapshot

For a managed Postgres provider, review supported backup/snapshot features and
actual configuration under separate approval. Availability in a dashboard is not
proof that a feature is enabled or included in the existing plan.

Minimum provider settings:

- Daily automated snapshots.
- Point-in-time recovery if your plan supports it.
- Alerts for failed backups.
- Separate staging database so restore drills do not touch production.

Manual `pg_dump` exports are still useful before migrations because they are portable across providers.

## Before Running Alembic In Production

Checklist:

- `git status` is clean.
- Latest tests pass.
- `alembic history` reviewed.
- Exact approved target revision and migration SQL reviewed; no moving-head or
  automatic startup migration is assumed safe.
- Fresh encrypted backup and manifest match the verified source/revision.
- Complete isolated restore, integrity and financial/queue checks passed.
- Production cutover and allowed follow-up requests are separately approved.

Do not run a backup/migration/smoke sequence from this guide alone. Prepare the
exact private command and target only within the approved operation window.

## Security Rules

- Never commit files from `backups\` or `exports\`.
- Never paste `DATABASE_URL` with password into chat, screenshots, README, or GitHub issues.
- Store service credentials only in approved private secret/recovery stores, not
  command history, command arguments, source or shared reports.
- Rotate the DB password if it is exposed.
- Limit database access by provider firewall/IP allow list where supported.
- Use a separate read-only database user later for analytics exports.

## Launch Gate

Do not open the backend to real customers until all are true:

- Production Postgres `DATABASE_URL` is configured.
- The exact approved revision and release passed their migration/CI/security gates.
- A fresh restore-verified encrypted backup of the verified source is available.
- Approved isolated restore and financial/queue checks passed with providers off.
- Separately approved production acceptance passes, not just readiness configuration.
- Recovery ownership, retention, loss/recovery targets and queue-aware rollback
  are reviewed; no schedule or service activation is implied by this checklist.

## Primary References

- [PostgreSQL pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html)
- [PostgreSQL pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html)
- [PowerShell history behavior](https://learn.microsoft.com/en-us/powershell/module/psreadline/about/about_psreadline)
