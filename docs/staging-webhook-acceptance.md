# Staging Webhook Acceptance

This checklist is not approval to change production, create a payment, start a
paid service, rotate credentials, or deploy an unreviewed branch. The provider
replay is paused while Razorpay Support confirms eligibility and access.

## Verified Evidence

| Check | Evidence | Limit |
| --- | --- | --- |
| Failed TEST payment | Order 23 remained failed, stock/cart retained, no purchase reward | Customer-visible state, not every ledger |
| Successful TEST payment | Order 24 placed/verified, stock decremented once, cart removed, one +50 purchase reward | Existing synchronous path, not the new inbox |
| Staging backup | Encrypted export fully restored in a disposable local PostgreSQL cluster | Backup must be refreshed before a later cutover |
| Staging schema | Dedicated staging identity checked; migration `0043_webhook_inbox` verified | Not production migration approval |
| Idle worker | One fenced empty-queue cycle; temporary heartbeat removed; no provider calls | Does not verify event processing |
| Replay preflight | Existing TEST payment authenticated; exact order/amount/currency checked; no adverse evidence; inbox empty | A point-in-time read-only check |
| New ingress configuration | Enabled readiness showed no pending/processing/dead-letter jobs and no worker heartbeat | Does not prove genuine webhook delivery |
| Reviewed worker/monitor preparation | Commit `6888e8274350d670181fdb8e84ef95eb2555ef47`; GitHub Actions run `50772126095` completed successfully | Production deployment job skipped; no service activation |
| Staging Sentry diagnostic | One request `staging-alert-4cf1057a69a44122a83d9635b29543ad`; user reported Sentry event `053ef3f7c26b4358b57e259f6097be39` | User-confirmed event receipt, not an independently inspected event or operational queue alert |
| Focused financial regression | Six selected test files: **121 passed in 171.57 seconds**, at `6888e827` | Temporary databases and mocked provider; external networking blocked |
| Staging heartbeat lifecycle | Graceful stop, forced stop and restart passed; temporary heartbeat cleanup verified; event tables unchanged | Bounded private Windows harness using the reviewed loop, not an installed service or monitor |
| One-cycle staging monitor alert | Sentry ingest HTTP 200; user confirmed event `6f7071a532234a0ea922df8124ccc550` for `payments.razorpay_inbox_worker_stale`, environment `staging`, and its email notification | Read-only diagnostic with a one-shot transport; one event/email path only, not all notification rules or continuous monitoring |

The recorded preflight relates only to `order_UD5tPaoFqijCL4`,
`pay_UD5xG4abMtZkKA`, local order 24, INR 501610 paise. Customer information,
connection strings, credentials and signatures do not belong in this document.

## Safe Resting State

While support is pending, require both Render staging flags to be `0`:

```text
RAZORPAY_WEBHOOK_INBOX_ENABLED=0
RAZORPAY_WEBHOOK_WORKER_ENABLED=0
```

Keep auxiliary `RAZORPAY_WEBHOOK_SERVICE_ENABLED` and
`RAZORPAY_WEBHOOK_MONITOR_ENABLED` absent or `0` too. A prior readiness response
is point-in-time evidence, not a fresh observation of the running settings.

Apply saved environment changes and confirm `/ready` reports the inbox as
`disabled`. The approved staging web release is `329da4f`; new local worker
changes do not imply that a different web commit has been deployed. Do not start
the worker, change the provider secret/URL, run migrations, or create a payment.
Do not assume the flags have been restored without checking the running service.

## Provider Replay Blocker

Razorpay documents replay separately from the order success page. Its self-service
flow is limited to unacknowledged events within seven days. Previously acknowledged
events may be ineligible. Support must confirm whether the selected existing TEST
event can be delivered again; the absence of dashboard controls is not evidence of
a backend failure.

Do not submit a date-range/bulk replay, select every event, or substitute a refund,
capture, new checkout, forged provider event, or locally signed request. Synthetic
tests cannot establish genuine Razorpay delivery latency. Do not change secrets to
make an older event validate; resolve any signature questions with Support.

References: [Replay eligibility and controls](https://razorpay.com/docs/webhooks/replay-events),
[support route and webhook history](https://razorpay.com/docs/webhooks/faqs).

## Resume Only When Eligible

1. Coordinate a bounded staging test window before Support or the user triggers
   anything. Recheck the approved staging service, database and TEST key mode.
2. Review fresh financial state and provider evidence. The prior snapshot is not a
   perpetual authorization. Stop on refund/dispute/hold, changed amounts, identity
   mismatch, unexpected queue records, or uncertain evidence.
3. Enable web ingress for that window, keeping the Render worker disabled. Submit
   only the approved existing `payment.captured` event to the main checkout URL,
   not a savings/custom-design endpoint. Do not create a new payment.
4. Record the provider's delivery result and the correlated
   `payments.razorpay_inbox_received` / `payments.razorpay_webhook_response` entries.
   A successful receipt requires durable storage; a fast 401 or local timing test
   does not pass the genuine delivery gate.
5. Inspect the saved receipt's event, order/payment IDs and scope before any local
   worker run. Use `--run --once --inbox-id <internal-32-hex-id>` only with fresh
   explicit staging configuration. Never claim any other due job as a fallback.
6. Verify completion and compare before/after order count, stock, cart and financial
   ledgers. An already finalized payment must not repeat financial effects.
   On retry/dead-letter/uncertainty, stop and inspect; no automatic manual replays.
7. Stop the local worker, remove only its temporary heartbeat after verification,
   and restore staging flags to `0`. Retain receipts and audit evidence. If a
   receipt remains pending, record its ID and an explicit review/drain plan rather
   than silently abandoning it or deleting it.

Do not claim a release pass until genuine provider delivery meets its deadline and
the selected worker run plus unchanged financial state are evidenced. Application
response timing alone is not provider round-trip timing.

## Local Verification While Support Is Pending

- The latest focused financial run selected `test_custom_design_advances.py`,
  `test_financial_api.py`, `test_order_cancellations.py`, `test_savings_holds.py`,
  `test_savings_reconciliation.py` and `test_webhook_inbox_financial.py`. All
  **121 tests passed** using `scripts/test_webhook_inbox_isolated.py`; the reviewed
  checkout remained clean. This was not a new full-suite or PostgreSQL run.
- Worker, financial handler, inbox migration and application timing suite:
  **81 passed, 17 subtests passed**.
- Login expiry, refresh rotation/reuse, logout, mocked phone OTP, admin capability
  separation, exact delivery PIN and delivery-rule projection/diagnostics suite:
  **74 passed, 12 subtests passed**.
- Selected-receipt financial tests cover an already-paid capture replay, provider
  timeout and currency mismatch. They assert unchanged stock/cart/reward effects,
  one final order, and no claim of an unrelated earlier-due receipt.
- Both refund and dispute events are tested before a later capture. Existing
  holds remain in place and purchase rewards are not repeated.
- These runs use synthetic credentials, isolated SQLite databases and an in-memory
  provider. Non-loopback Python networking is blocked by the launcher. No Neon
  access, actual SMS, provider order/payment, migration of a live database, deploy
  or Git push occurred in these runs.
- Ruff lint/format checks and the patch whitespace check passed. These focused
  results are not a fresh full-repository regression run or live acceptance pass.

Private operator helpers must be run with Python's `-I` option so a local
`operator.py` cannot shadow the standard-library module. Keep secrets in hidden
prompts, never in command arguments or Git. Commit-pinned private checks must be
reviewed after a new source commit; do not remove their guards to make them run.

## Still Required Before Production Promotion

Local, default-off staging supervision preparation is described in
[Staging Webhook Supervision](staging-webhook-supervision.md). It does not activate
a service or satisfy the production worker/alert-delivery gates by itself.
A separate [production entry preparation](production-webhook-preparation.md) is
also local-only; no production connection, migration or activation is approved.

The one staging alert diagnostic is complete. Its private helper reported Sentry
SDK acceptance and no separate webhook acceptance; the user then supplied the
Sentry event ID above. Do not resend that diagnostic. This does not establish
delivery of queue-condition alerts, destination notification rules, or any
supervised monitor. Do not infer that an optional webhook is configured from its
false acceptance result.

The separately approved, bounded staging heartbeat lifecycle exercise passed at
`6888e827`. A private parent supervised three child runs of the reviewed loop:
graceful stop, forced stop, and restart followed by graceful stop. Empty event/job
tables were fenced against writes throughout; the child SQL guard permitted only
owned heartbeat writes, and the financial handler was denied. The token-free
result reports verified cleanup, unchanged event tables, zero processed events,
zero provider calls, no saved credentials, and no Render settings change. No test
worker remains running. The one-use attempt marker must be retained; do not rerun
this exercise automatically.

This is not an installed supervisor/restart-policy test, host-outage exercise,
processing/retry acceptance, or queue-monitor alert-delivery pass. Those remaining
operations need separate scope review and approval, including exact host/command,
process-only flags, credential handling, bounds, cleanup and evidence. Real replay
processing remains blocked on Support confirmation and a coordinated test window.
Flutter non-payment acceptance can continue independently against the same staging
API. Production connections, service installation and activation remain unapproved.

A separately approved one-cycle staging monitor diagnostic subsequently completed
using read-only database access and the real monitor/backend scrubber. Sentry
ingestion returned HTTP 200, and the user confirmed the exact worker-stale Event
ID in the evidence table above. No worker or persistent monitor was started, no
heartbeat was written, no provider call occurred, and Render settings/credentials
were not changed or saved. The one-use marker is retained; do not repeat the
diagnostic. The user also confirmed receiving an email regarding this exact event.
This verifies one expected condition reaching Sentry and its email notification,
not other recipients/channels/rules, other queue conditions, host-outage handling,
continuous monitoring, or installed-service retry policy.

- Genuine provider ACK evidence and staging processing of the selected receipt.
- Reviewed, supervised worker operation with restart/retry behavior and queue-age,
  stale-heartbeat and dead-letter monitoring. No paid service is authorized here.
- Missed-event reconciliation ownership and operating instructions; do not assume
  that a local test starts a scheduler or configures external alerts.
- Refreshed backup/restore evidence, target identity checks, rollback/drain plan,
  and an explicitly approved production cutover.
- Flutter acceptance against the same staging API: refresh after actual expiry,
  logout/revocation, cart/delivery quote and TEST checkout error/success states.
  Reload alone does not prove token renewal.

The [Flutter staging handoff](flutter-staging-acceptance-handoff.md) starts with a
current-checkout target audit and offline tests on the Flutter computer. It does
not authorize production connections, staging mutations, paid provider actions or
new payments; on-device actions need a separately approved scope.

These are release gates, not a claim that existing unit-tested features are absent.
