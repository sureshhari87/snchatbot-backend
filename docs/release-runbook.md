# Release Runbook

Use this checklist before every staging or production release.

Current local integration preparation is described in
[Release Alignment](release-alignment.md). It combines the reviewed worker line
with the reported Render feature line without a commit or deployment. Historical
checkpoint counts below are not validation of this combined candidate.

This is a procedure guide, not authorization to execute a release. Production
connections, migrations, provider actions, hosting purchases and service
installation/activation need separate explicit approval. Read the current
[staging acceptance evidence](staging-webhook-acceptance.md),
[worker/monitor preparation](production-webhook-preparation.md), and
[Flutter handoff](flutter-staging-acceptance-handoff.md) first. CI success alone
does not pass these live acceptance gates.

## Local Review Checkpoint

Recorded on 2026-12-28 for reviewed source
`dcf6acc0c20aea0d90f68d420038bf5ad3acaf82`. This is evidence, not release approval.

| Check | Recorded Result | Limit |
| --- | --- | --- |
| Focused isolated regression | 295 passed, one skip, 29 subtests passed | Not a fresh full-suite or coverage result |
| Separate local PostgreSQL follow-up | 39 passed, no skips; seven disposable clusters stopped | Includes the previously skipped monitor test; synthetic data, not provider delivery or real financial-ledger audit |
| Exact-commit GitHub CI | Dependency audit failed on Pillow; isolated container staging and production deployment skipped | Green status from an older commit must not be reused |
| Local CI preparation | Existing inbox PostgreSQL tests added to the existing isolated job | Uncommitted/unpushed; no deployment rules, permissions or secrets changed |
| Live acceptance | Genuine durable webhook acceptance and Flutter on-device results remain pending | No replay, new payment or production operation is authorized |

The primary operator, opening/closing review cadence plus urgent alerts, and a
backup role are recorded in the local operating plan. Response deadline, backup
availability, out-of-hours coverage and always-available hosting remain unverified.
No schedule, worker or monitor was activated. Recheck this checkpoint against the
exact candidate release before any later promotion.

## 1. Build The Same Image For Every Environment

Build once, then promote the same image from staging to production.

```bash
docker build --pull=false -t snchatbot-backend:<release-tag> .
```

Runtime config must come from environment variables or platform secrets, not code edits.

Required production-style variables:

```text
APP_ENV=production
APP_DEBUG=0
SECRET_KEY=replace-with-production-secret
DATABASE_URL=<database-url>
CORS_ORIGINS=https://your-frontend.example
TRUSTED_HOSTS=your-api.example
HTTPS_REDIRECT=1
PROXY_HEADERS=1
FORWARDED_ALLOW_IPS=*
HOST=0.0.0.0
PORT=7860
WEB_CONCURRENCY=2
```

## 1a. Admin Account And RBAC Gate

First verify the existing authorized backend admin for the exact environment.
Do not create another account, promote a customer, reset a password or enable
bootstrap merely because a release is being prepared. Use separate existing
customer and admin identities; Render/Sentry credentials are not backend login
credentials. Staging permission evidence does not establish production access.

Keep `ADMIN_BOOTSTRAP_ENABLED=0` during normal operation. If no authorized admin
exists, account provisioning requires a separately reviewed target and explicit
approval; it is not a routine deployment step. Keep credentials in the approved
private credential store, not command arguments, source or shared reports.

Under a bounded, approved identity check, confirm the customer is non-admin and
receives `403` on `/admin/capabilities`, while the existing admin receives `200`
with the required capabilities. Do not call management endpoints or alter roles
to make the check pass. Expired sessions, wrong identities and failed sign-ins
stop without automatic retries; preserve their evidence.

## 2. Reverse Proxy And HTTPS

Terminate HTTPS at the platform load balancer or reverse proxy. Forward traffic to the app container over the internal network.

The proxy must send:

- `X-Forwarded-Proto: https`
- `X-Forwarded-For`
- `Host`

The app container should run with:

```text
PROXY_HEADERS=1
FORWARDED_ALLOW_IPS=<proxy-ip-or-*>
HTTPS_REDIRECT=1
TRUSTED_HOSTS=<public-api-host>
```

For Nginx-style reverse proxies, use the same idea:

```nginx
proxy_set_header Host $host;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_pass http://snchatbot-backend:7860;
```

## 3. Migration Review

Before release:

```bash
alembic current
alembic history
alembic upgrade head --sql
```

Review the generated SQL for destructive operations. For risky changes, create a manual rollback plan before continuing.

Apply migrations only during an explicitly approved release step, after private
verification of the exact project/branch, database, role, current revision and
tested restore. Select the reviewed target revision; do not apply a moving branch
head blindly. A successful SQLite migration is not a PostgreSQL migration check.

The following command is a template, not a command to execute as written:

```bash
alembic upgrade <approved-revision>
```

Keep `RUN_MIGRATIONS_ON_STARTUP=0` and automatic pre-start migrations disabled in
normal production and auxiliary worker/monitor processes. Migrations are a
separate approved operation, not part of starting or restarting those processes.

## 4. Backup Before Migration

Before an approved migration, privately verify the source identity and obtain a
fresh restore-verified backup of that exact source/revision. See
[database-backup-plan.md](database-backup-plan.md) for target, credential,
encryption, isolated-restore and queue/financial validation requirements.

Do not invoke the generic backup CLI using an inherited or unverified
`DATABASE_URL`. It does not approve the target, encrypt its output or verify a
restore. A non-empty dump and a success manifest prove export completion only,
not recovery readiness. Use the separately reviewed private operator procedure;
do not paste credentials into commands or copy an old manifest's restore hint.
No backup, restore, database connection or migration is authorized by this guide.

## 5. Staging Smoke Tests

GitHub Actions' `Isolated Container Staging` job currently builds the deployment
image, starts a disposable loopback PostgreSQL service/container, applies its
isolated migrations and checks local readiness/contracts. It does not deploy to
Render/Hugging Face or verify real Firebase, SMS, LLM, payments or webhook delivery.
It does not require a live `STAGING_BASE_URL` secret. Do not add real credentials
to this job. Review `.github/workflows/tests.yml` for the exact workflow at the
release SHA.

Real staging acceptance is separate. After approval of the actual deployed
artifact, target and allowed requests, the existing smoke-test command is:

```bash
SMOKE_BASE_URL=https://your-staging-api.example \
SMOKE_EXPECT_LATEST_CHAT_CONTRACT=1 \
python scripts/smoke_test.py
```

Do not treat this command as permission to call production or to register test
customers, send notifications or invoke paid providers. Review the smoke script's
requests and options first. Record the running staging commit, sanitized request
IDs and actual results. The Flutter target audit must include all API clients and
Firebase/Firestore/Functions targets, not only the Sona base URL override.

## 6. Production Deploy

Production deployment should only happen after:

- quality checks pass
- tests pass with coverage above 80%
- Bandit and pip-audit pass
- Docker build succeeds
- staging deploy succeeds
- staging smoke tests pass
- database backup is complete
- migrations have been reviewed and applied

### Dependency Audit Blocker

At the read-only review of [CI run 169](https://github.com/sureshhari87/snchatbot-backend/actions/runs/50997234577),
`pip-audit` failed on Pillow `13.0.0`, reporting `CVE-2026-137940` with no fix
version in its output. The [maintainer advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)
lists `13.1.0` as patched, while [official PyPI metadata](https://pypi.org/pypi/Pillow/json)
reported `13.0.0` as the latest stable release when checked. This is a recorded
point-in-time blocker, not a permanent claim about future release availability.

Do not disable the audit, add an ignore, downgrade to another affected release or
install an arbitrary source build to make CI green. Recheck official release and
advisory metadata; when a patched supported release is published, review the
dependency change, raise the affected minimum version, and run image-processing
regressions, dependency audit and full CI. No dependency or deployed service was
changed during this review. Production promotion remains blocked until resolved.

### Inbox And Operational Gates

For the durable checkout inbox, also require:

- genuine provider delivery/ACK evidence and the approved selected-receipt test
- approved always-available API/worker hosting, compatible release/configuration,
  least-privilege roles and native supervision/stop/restart acceptance
- continuous queue/heartbeat monitoring plus independent host-outage detection
- named reconciliation operator, review schedule and escalation owner
- reviewed [covered-hours checkout admission](checkout-covered-hours.md), where
  selected by the owner; both flags default to zero and existing-payment
  verification/webhooks must remain available outside new checkout hours
- Flutter on-device acceptance, including actual token expiry and account isolation
- an approved queue drain/rollback plan and explicit production cutover approval

The one-cycle staging worker-stale event and email check is useful evidence, not
proof that a persistent monitor is installed or other alert conditions work.
Keep all worker, service, monitor and production-approval flags disabled until the
separately approved activation. Existing savings/custom-design webhook routes are
not automatically covered by the main checkout inbox.

The current `Production Deploy` workflow job is conditional on a push to `main`
and successful dependencies. If its deploy webhook is configured, merging/pushing
to `main` can trigger a deployment. Do not merge a feature branch, dispatch a
workflow or configure `PRODUCTION_DEPLOY_WEBHOOK` merely because CI is green.
Feature-branch CI and `[skip render]` commit messages are not production cutover
approval. No webhook, environment protection or auto-deploy setting is changed
by this runbook.

## 7. Rollback Procedure

Before changing a release, use the approved maintenance procedure to control new
checkout creation, webhook ingress and worker claims. Do not casually disable or
change provider webhook URLs/secrets. Account for in-flight handlers, committed
receipts, leased jobs and financial writes before selecting a rollback action.

Application rollback, only after approval:

1. Repoint production to the previous known-good image tag.
2. Confirm `/health` and `/ready` return `200`.
3. Run `python scripts/smoke_test.py` against production.
4. Review logs for auth, chat, and database errors.

An HTTP 200 alone is insufficient: inspect the inbox dependency, pending/retry/
processing/dead-letter state, heartbeat age and alert destination. The inbox is
optional in the existing readiness response. An old artifact must be compatible
with the current schema and retained jobs before rollback; do not switch from
inbox processing to a legacy synchronous path without reviewing both paths.

Durable queue handling:

1. Stop new claims through the approved supervisor procedure and allow current
   handlers to finish within the reviewed grace period. Record unresolved work.
2. Inspect active leases and receipt/job states read-only. A forced stop does not
   prove a business transaction rolled back; settlement can commit before queue
   completion. Preserve idempotent retry and fencing.
3. Retain committed receipts, job history and financial audits. Never delete or
   truncate the queue, alter immutable receipts, bulk-clear leases or requeue
   dead letters merely to make readiness healthy.
4. Record the reviewed recovery/drain owner and compatible worker artifact.
   Disabling ingress does not process old jobs. Do not acknowledge unpersisted
   events or silently abandon pending receipts.
5. Resume only the approved scope after financial/provider evidence review. A
   new checkout, capture, refund, hold release or replay needs its own approval.

Database rollback:

1. Prefer forward fixes for already-live customer data.
2. If the release has not accepted new writes, restore the pre-release backup.
3. If an Alembic downgrade is safe and tested, run `alembic downgrade <previous_revision>`.
4. Confirm `alembic current`, `/ready`, and smoke tests.

Never downgrade a production database without checking whether customer data
created after the release would be lost. Do not assume inbox migrations are
reversible with existing receipts. Restoring an older backup can erase orders,
payments and queued work accepted after the snapshot; it is not an automatic
response to an application failure. Prefer an approved forward fix when needed.

## 8. Reconciliation Is Not A Read-Only Monitor

Saved-ledger reporting in [financial-reconciliation-reporting.md](financial-reconciliation-reporting.md)
is staging/test-only and makes no provider calls. It cannot prove provider payment
status, authorize repayment, release a hold or substitute for the inbox worker.

`POST /admin/payments/razorpay/reconcile` is different: it requires
`support:manage`, fetches provider evidence, can finalize eligible existing orders
and commits audit/business changes. It is not a harmless health probe. Financial
reservations require their dedicated reconciliation paths; do not bypass that
restriction with the legacy batch route.

Do not run or schedule any reconciliation route without reviewing its current
implementation, target, bounded scope and possible writes under separate
approval. Assign an operator, cadence, escalation owner and evidence requirements;
documentation does not install a scheduler. Unknown provider outcomes must not
cause a second payment attempt or an automatic refund/hold release.
