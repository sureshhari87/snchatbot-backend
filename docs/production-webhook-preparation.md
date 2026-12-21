# Production Webhook Service Preparation

The owner approved LOCAL CODE PREPARATION only. This is not approval to connect
to production, start a worker/monitor, send an alert, replay a webhook, create a
payment, provision hosting, change secrets, migrate, deploy or cut over traffic.
No real production target or credential is embedded in this patch.

## Separate Entry Point

`scripts/production_webhook_service.py` is default-off and separate from both
staging commands. No arguments means no configuration loading, database access or
monitoring/provider access. Staging commands still reject production. Their worker
runs remain bounded and receipt-filtered; the production service does not accept
an `--inbox-id` or manual replay selector.

Future separately approved operations have distinct modes:

- `--check`: read-only database identity/schema/worker-permission checks; no
  application import, heartbeat, alert or payment-provider authentication.
- `--check --check-role monitor`: additionally rejects inbox mutation privileges.
- `--serve`: continuous scope-filtered queue processing until shutdown/failure.
  Done/dead-letter results do not stop other due jobs from being examined.
- `--monitor`: continuous read-only observation through the shared privacy-safe
  alert path. It never claims jobs or writes a heartbeat.

Do not run any of those production modes during this preparation. Even a
read-only production connection requires a separate approved window.

## Default-Off Gates

Keep all of these at `0` or absent; no environment values were changed here:

```text
RAZORPAY_WEBHOOK_PRODUCTION_APPROVED=0
RAZORPAY_WEBHOOK_INBOX_ENABLED=0
RAZORPAY_WEBHOOK_WORKER_ENABLED=0
RAZORPAY_WEBHOOK_SERVICE_ENABLED=0
RAZORPAY_WEBHOOK_MONITOR_ENABLED=0
```

The first gate is required even for `--check`. It is an operator activation gate,
not an authentication mechanism or proof of external approval. Serving additionally
requires ingress/worker/service flags; monitoring requires ingress/monitor flags.
No flag is changed automatically by the code, a local test or a Git push.

## Target And TLS Checks

The private environment must explicitly specify APP_ENV=production, TESTING=0,
a LIVE key ID, and DATABASE_URL with the same host/database/user as these public
target pins:

```text
RAZORPAY_WEBHOOK_DB_HOST
RAZORPAY_WEBHOOK_DB_NAME
RAZORPAY_WEBHOOK_DB_USER
```

The URL must be synchronous PostgreSQL on the reviewed direct endpoint. It rejects
SQLite, localhost, the staging identity/known staging host, Neon pooler names,
nonstandard ports and connection-override query parameters. Pins establish an
exact configured target; an operator must still confirm its provider project and
branch. Do not infer branch identity from a similar-looking hostname.

This auxiliary process requires `sslmode=verify-full` and `sslrootcert=system`,
using libpq 16 or newer. If channel_binding is supplied it must be `require`.
System CA availability must be verified on the eventual host. There is no fallback
to encrypted-but-unverified TLS. The existing web service URL is not modified by
this requirement. Review a separate direct worker/monitor connection string in a
private environment; do not replace production credentials as part of preparation.

Inherited libpq variables and TLS trust overrides are removed before runtime setup.
Read-only preflight checks the connected database/user, transaction mode,
non-superuser/non-RLS-bypass role, exact `0043_webhook_inbox` revision, inbox tables
and permissions. Newer/older revisions require review, not automatic upgrade.
The monitor role must lack inbox INSERT/UPDATE/DELETE/TRUNCATE permissions. The
worker needs queue-update and heartbeat permissions plus the normal financial
handler grants. No role, grant, schema, approval file or private environment file
has been created by this patch.

Sources: [PostgreSQL certificate and hostname checks](https://www.postgresql.org/docs/18/libpq-ssl.html),
[system trust-root connection options](https://www.postgresql.org/docs/18/libpq-connect.html#LIBPQ-CONNECT-SSLROOTCERT).

## Financial Configuration

The worker must share the exact reviewed web artifact, LIVE provider account,
normal SQL checkout configuration and existing voucher encryption key. Key-format
validation is not provider authentication. Do not generate replacement keys.

REWARDS_VOUCHERS_ENABLED must be `1`. Explicit `0`/`1` values matching the web
release are required for referrals, savings, custom designs and custom-design
balance flags. Invalid dependency combinations are rejected. Review any other
feature-specific configuration before activation; do not silently disable a live
financial feature to pass startup.

Debug, automatic migrations, admin bootstrap, recovery export, push sending and
Firestore commerce must remain disabled in these auxiliary processes. The normal
main:app module is required. Startup also performs the existing full application
schema dependency check in a read-only transaction before starting loops.

This is only the main checkout inbox. Dedicated savings/custom-design webhook
routes are not automatically moved behind it. The existing handlers retain
payment evidence, amount/currency, ownership, hold, stock/cart and reward authority.
There is no automatic refund, hold release, new checkout/capture, receipt deletion
or dead-letter requeue added here.

## Supervision And Shutdown

Shared loop internals preserve staging validation; separate production wrappers
require the exact enabled `production:live` scope. Production processing is not
limited to one receipt, but never claims another scope. Signals set a flag; current
handling can finish before another claim. Database/process failures exit nonzero
for the supervisor. A forced kill can interrupt grace, so leases and idempotent
reprocessing remain required. Cleanup deletes only the process's own heartbeat.

The `.service.example` files are disabled text examples, not installations. They
require separate approval files, private environment files, an unprivileged OS
account, reviewed paths and hosting. No systemd/Render service or paid plan was
created. Native Linux service behavior and host stop-grace settings remain an
acceptance gate. A co-located monitor cannot detect complete host loss by itself;
independent monitoring is needed, including JSON health fields rather than HTTP
200 alone. Existing readiness treats the inbox as optional.

## Before Any Live Activation

Local verification of this preparation: **272 focused tests and 17 subtests
passed**, including staging guard regressions and two new disposable local
PostgreSQL clusters. Twelve existing Sentry deprecation warnings remained.
Production connection identities, role checks and provider configuration were
synthetic/mocked; real certificate negotiation, credentials and production role
permissions have NOT been tested. External Python networking was blocked during
the regression run. Whole-repository Ruff formatting/lint, secret hygiene,
changed-runtime Bandit and patch whitespace checks passed. The disabled production
unit examples were parsed, not installed or run under native systemd.

1. Review and commit this local preparation, pass CI, and complete staging replay
   and real alert-delivery acceptance. Local timing/SDK acceptance is not proof of
   provider round-trip latency or remote notification delivery.
2. Approve and verify the production project/branch/roles, release artifact,
   financial feature profile, provider account and direct TLS connection privately.
3. Create a fresh encrypted backup, restore it into an isolated target, review
   migration/drain/rollback procedures and approve any required schema change.
4. Approve the host and supervisor setup and independently test process restart,
   host outage, queue backlog, dead letters, stale worker and notification delivery.
5. Obtain explicit approval for production connections/installation/activation.
   Start no service just because this code exists or a repository was pushed.
6. Monitor captured-payment reconciliation and financial invariants; do not create
   a new payment/refund or release a hold without its own authorization.

Flutter acceptance and the final production cutover remain separate gates in
[Staging Webhook Acceptance](staging-webhook-acceptance.md).
