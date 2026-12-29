# Checkout Webhook Inbox (Local Preparation)

Status: disabled-by-default implementation. No deployment, remote migration,
provider configuration change, payment, or live replay is part of this work.
Actual staging acknowledgment latency must be measured after a separately
approved deployment. Local timing tests do not prove provider delivery timing.

The dated staging evidence and remaining live acceptance gates are tracked in
[Staging Webhook Acceptance](staging-webhook-acceptance.md). Those historical
staging operations are separate from this implementation's local test runs.

## Behavior

- Only the existing `POST /payments/razorpay/webhook` checkout entry point is
  covered. Dedicated savings/custom-design webhook routes are unchanged.
- The existing raw-body HMAC check runs before parsing or storage. Invalid
  signatures cannot enqueue work. Existing request-size limits remain in force.
- When enabled, a successful response means the receipt and its job committed
  together. It does NOT mean payment settlement succeeded. Storage failures return
  503 so the provider can retry. There is no in-memory/background-task fallback.
- Original event IDs and raw-body hashes deduplicate receipts within environment,
  key mode, and provider account. A reused event ID with different bytes returns
  409 and logs an error. Missing event IDs use a raw-body hash fallback.
- Immutable receipts retain only IDs, event names, settlement-relevant amount,
  currency/status fields, received time, and the request ID. Signatures, full raw
  bodies, contact details, notes, and card information are not retained.
- Duplicate acknowledgments use a non-locking receipt read, not the worker's job
  lock. The existing webhook response timing middleware still measures the ACK.

## Worker

The separate worker claims due jobs with a lease and PostgreSQL
`FOR UPDATE SKIP LOCKED`. A fencing token rejects stale claims. It keeps the job
locked while a separate business session calls the existing
`apply_razorpay_webhook` dispatcher. All existing ownership, amount/currency,
provider-evidence, inventory, cart, reward, refund, dispute and hold rules remain
in the existing financial handlers.

Business settlement commits before queue completion. A crash between those
commits causes at-least-once reprocessing; existing financial idempotency must
prevent duplicate effects. Some existing handlers commit internally, so the queue
does not pretend it can roll back an already committed financial action.

Transient failures and unmatched/unfinalized outcomes retry with capped exponential
backoff and jitter. Validation conflicts require review. Exhausted jobs become
`dead_letter`. Structured worker errors contain categories and receipt/request
IDs, not raw exception text or payloads. No automatic hold release, refund,
requeue endpoint, destructive cleanup or new payment creation is added.

## Activation Controls

Defaults are off. These are documented settings, not changes to any environment:

| Setting | Default |
| --- | --- |
| `RAZORPAY_WEBHOOK_INBOX_ENABLED` | `0` |
| `RAZORPAY_WEBHOOK_WORKER_ENABLED` | `0` |
| `RAZORPAY_WEBHOOK_MAX_ATTEMPTS` | `8` |
| `RAZORPAY_WEBHOOK_LEASE_SECONDS` | `120` |
| `RAZORPAY_WEBHOOK_RETRY_SECONDS` | `5` |
| `RAZORPAY_WEBHOOK_MAX_RETRY_SECONDS` | `900` |
| `RAZORPAY_WEBHOOK_HEARTBEAT_SECONDS` | `300` |

Migration `0043_webhook_inbox` adds only inbox tables and receipt-immutability
guards. It does not backfill historical events or mutate financial tables.
Downgrade refuses to discard any stored receipt. When the inbox is disabled,
readiness does not require these new tables and the existing synchronous webhook
path is retained.

Before changing staging from `0042` to `0043`, deploy the staging-launcher
compatibility fix in `scripts/local_staging.py`. It explicitly recognizes `0043`,
checks all three inbox tables, and preserves every `0042` predecessor schema and
database identity check. The original `f1cef0b` deployment did not contain this
restart compatibility update. Do not migrate while that older launcher is live.

The worker needs persistent PostgreSQL, matching environment/key mode and the same
payment credentials/configuration as the web service. Non-production live keys are
rejected. Scope changes or credential-mode changes require a drain/review plan;
the worker never silently processes another scope's backlog.

`scripts/webhook_inbox_worker.py` does nothing without `--run` and both enable
settings equal to `1`. `--once` bounds a future approved run to one event. It
refuses a working-directory `.env`. Do not start it against staging or production
as part of this local review.

The entry point is currently staging-only. It verifies the exact
`STAGING_NEON_HOST`, dedicated `staging_owner` / `snchatbot_staging` identity,
TLS/direct endpoint, and exact `0043` schema before importing the payment runtime.
`--check` performs only this read-only preflight, without payment-provider credentials,
heartbeat writes, queue claims, or feature activation. `--run` additionally
requires TEST payment credentials, SQL financial checkout configuration, the same
voucher encryption key already used by Render staging, and disabled push delivery.
Do not generate a replacement encryption key for the worker. It discards inherited
libpq defaults that could otherwise redirect the connection. Production worker
activation requires separate review; it is not supported by this staging entry.

For the one-event staging acceptance test, processing additionally requires
`--run --once --inbox-id <internal-receipt-id>`. This ID is the 32-character
`inbox_id` from durable ingress, NOT a Razorpay `pay_`, `order_` or header event ID.
The queue claim is filtered by both scope and this exact receipt. A missing,
completed, locked, or wrong-scope receipt never falls back to unrelated work.
This test entry deliberately refuses unbounded/background processing. The earlier
idle-only private probe was pinned to commit `078a728` and must not be rerun after
this interface change.

## Visibility and Future Release Gates

`/ready` includes `razorpay_inbox` with pending/processing/dead-letter counts and a
recent-worker flag. The optional component reports `degraded` for missing/stale
workers or dead letters. It is not an overall readiness kill switch: a temporary
worker outage must not prevent durable ingress from receiving provider retries.
Missing inbox tables are still caught by the critical database schema check when
ingress is enabled.

Before any future activation: review the patch, back up the target DB, apply the
new migration with approval, provision a supervised worker, add backlog-age,
dead-letter and stale-heartbeat alerts, and approve a staging-only activation.
Require real captured-event ACK measurements below the provider deadline,
failure/duplicate/out-of-order checks, and unchanged financial ledgers before
production promotion. Do not disable ingress while unprocessed receipts remain
without an explicit drain plan. Archive retention must preserve the dedupe record;
there is intentionally no automatic receipt deletion in this patch.

## Isolated Verification

The test launcher clears inherited service configuration, uses an empty working
directory, supplies synthetic settings and blocks non-loopback Python networking.
Only public Python migration files are copied into that directory for older tests
that load migration source relative to the working folder.
It never uses `DATABASE_URL` from the shell or a `.env` file.

From this checkout, using the existing local virtual environment:

```powershell
& 'C:\Users\Dell\snchatbot-backend\.venv\Scripts\python.exe' scripts\test_webhook_inbox_isolated.py tests/test_webhook_inbox.py tests/test_webhook_inbox_migration.py tests/test_webhook_inbox_postgres.py tests/test_webhook_timing.py --postgres-bin 'C:\Program Files\PostgreSQL\18\bin'
```

The PostgreSQL test fixture creates a new random-password cluster on a random
loopback port with synthetic records only, then stops it in cleanup. It never
connects to Neon or an existing PostgreSQL server. Logs/results stay under a new
temporary directory printed by the launcher. PostgreSQL tests skip unless the
explicit local-binary option is provided.

## Local Verification: 2026-12-17

- Broad isolated regression run: **1,899 passed, 108 skipped, 126 subtests passed**.
  The skipped tests retain their opt-in/live-service prerequisites; they are not
  claimed as verified. Thirteen existing HTTP upload/Sentry deprecation warnings
  were reported.
- Final focused run: **58 passed, 17 subtests passed**, including five separately
  created password-protected loopback PostgreSQL clusters and migration guards.
- The focused tests cover concurrent duplicate receipt insertion, fast duplicate
  reads during worker locks, expired leases/fencing, retry exhaustion, crash
  recovery, immutable receipts, old-schema compatibility with the feature off,
  and actual financial handlers with an in-memory provider. Stock/cart/reward
  effects and refund holds remain idempotent in these synthetic tests.
- No deployment, Git push, live database migration, provider setting change,
  actual webhook replay, new provider order, or payment was performed.
- Real staging ACK timing remains unverified for this new path. The previously
  observed late acknowledgments remain a release blocker until a separately
  approved staging deployment and provider-timed verification are completed.

## Reviewed release integration: 19 December 2026

This candidate applies only the inbox delta from 31c7929 to 078a728 onto reviewed
release d76f0d1. Refund/dispute classification, browser-origin and private catalogue
protections, Silver 999, and timing middleware are retained. The earlier local test
counts above describe the upstream branch; combined candidate results are recorded
separately in the integration handover. Inbox and worker remain off by default.
No deployment, remote migration, worker activation or provider call is included.

After migration to 0043, the old d76f0d1 launcher is not a compatible rollback
target. Keep a 0043-compatible source and use a separately reviewed disable/drain
plan; do not reuse the earlier 0042 source-only rollback procedure. No remote
migration or activation is authorized by these local results.
