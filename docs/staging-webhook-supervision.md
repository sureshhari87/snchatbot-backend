# Staging Webhook Supervision Preparation

Local preparation only. No service is installed or running, no environment values
are changed, and no replay, payment, migration or external alert is sent by this
work. The staging CLI and staging loop wrappers reject production; do not weaken
those guards or change APP_ENV to reach a production database. A separately
approved local-only production entry preparation is documented in
[Production Webhook Preparation](production-webhook-preparation.md); it is not activated.

## Components

- `scripts/staging_webhook_service.py` is a separate default-off command. The
  original one-shot `scripts/webhook_inbox_worker.py` remains unchanged.
- Worker cycles use the existing leased, fenced, idempotent financial handlers.
  They filter every claim to one explicit receipt. A successful or dead-letter
  result ends this bounded staging worker; it never selects a different job.
- SIGINT/SIGTERM set a stop flag. The current handler finishes before the loop
  stops claiming work. A forced kill can interrupt that grace period; existing
  lease expiry and financial idempotency remain necessary after restart.
- Only this process's random worker heartbeat is removed during cleanup. Failed
  cleanup is logged without database details; stale records are not bulk-deleted.
- The independent monitor uses read-only PostgreSQL transactions. It does not
  call payment APIs, write heartbeats, claim/requeue jobs or alter financial data.
  It requires an existing approved alert destination, not just log-only output.

## Gates And Configuration

The CLI refuses `.env` files. It requires the existing staging target checks:
APP_ENV=staging, TESTING=0, dedicated staging role/database, exact
STAGING_NEON_HOST, direct Neon TLS URL and migration `0043_webhook_inbox`.
Inherited libpq connection defaults are discarded. Startup performs read-only
schema checks, never migrations or seeding.

Default-off activation settings, to remain absent or `0` during preparation:

```text
RAZORPAY_WEBHOOK_INBOX_ENABLED=0
RAZORPAY_WEBHOOK_WORKER_ENABLED=0
RAZORPAY_WEBHOOK_SERVICE_ENABLED=0
RAZORPAY_WEBHOOK_MONITOR_ENABLED=0
```

Only a separately approved staging worker run may set the first three flags to
`1` in its own process. It additionally needs existing TEST payment credentials,
REWARDS_VOUCHERS_ENABLED=1, the same voucher encryption key used by the web service,
and an explicit REFERRALS_ENABLED value matching the reviewed web configuration.
Do not replace encryption keys or silently omit enabled financial features.

The monitor requires ingress and monitor flags `1`, but does not need worker/service
activation, payment secret or voucher key. Its process forces database read-only
mode. Use existing approved monitoring configuration; absence of both Sentry and
an alert webhook is a startup failure. Do not put connection strings, webhook
URLs with credentials, API keys or tokens into command arguments or Git.

Both modes require `--max-cycles` from 1 through 300. Worker mode also requires
`--inbox-id` with the internal 32-hex receipt ID, not a payment/order/provider event
ID. A cycle bound is not a wall-clock cancellation of an in-flight transaction.
Keep migrations, bootstrap/recovery export, Firestore commerce and push sending
disabled in these auxiliary processes.

After an approved run: stop both processes, confirm receipt/job state, retain audit
evidence, record any unresolved receipt and review/drain plan, and restore web
ingress and all auxiliary activation flags to `0`. Never delete receipt history.

## Health And Alerts

Read-only health reports scope-limited pending/retry, processing, dead-letter and
expired-lease counts; the oldest waiting receipt age; and worker heartbeat age.
Foreign scopes and completed receipts do not inflate this backlog age. A future
heartbeat more than five seconds ahead is not considered healthy.

| Condition | Default | Alert suffix under `payments.razorpay_inbox_` |
| --- | --- | --- |
| Missing/stale worker | Existing heartbeat budget, normally 300 seconds | `worker_stale` |
| Waiting receipt too old | 300 seconds | `backlog` |
| Dead letter exists | Any | `dead_letter` |
| Processing lease expired/missing | Any | `lease_expired` |
| Queue database read unavailable | Any | `database_unavailable` |
| Worker service failure | Nonzero failure path | `worker_failed` |

Monitor `--backlog-seconds` accepts 30..86400; `--alert-repeat-seconds` accepts
60..86400 and defaults to 900. Polling defaults to 30 seconds for the monitor and
2 seconds for the worker. Worker polling must fit within its heartbeat budget.

Each condition is attempted immediately, then repeated at the configured interval.
Recovery clears its process-local throttle so a new occurrence is visible.
Sender failure is contained and retried after that interval, not in a tight loop.
Throttle state is not durable or shared: restarting/duplicating monitors can repeat
alerts. Plan the number of monitor instances and configure destination-side rules.

The existing alert sender forwards these closed event names to Sentry independently
of the optional webhook. Only bounded numeric queue metrics are added to the
Sentry metadata allowlist. No customer/contact data, receipt/payment/order IDs,
payloads, exception text, URLs or credentials are attached to these alerts.
`webhook_accepted` is not an end-to-end delivery proof, and a false webhook result
does not establish that a separately configured Sentry attempt failed.

## Disabled Supervisor Examples

The two files under `docs/examples/` are `.service.example` files only. They are
not installed, enabled or referenced by Render/Docker/GitHub deployment settings.
They require separate approval files, a dedicated unprivileged OS account, private
environment files outside the repository and reviewed installation paths. No such
files, account, service or paid hosting have been created.

The example restart policy limits repeated failure restarts. Clean completion of
the bounded staging test does not restart it. Review the stop grace period against
real handler duration before use. A monitor in the same machine cannot alert when
that entire machine is down: independent uptime/log monitoring is still required.

Exit code 0 means the bounded command completed, not that a payment is settled.
Inspect the selected job state and financial evidence. A receipt left in retry or
processing is still pending acceptance, even if its test process ended cleanly.

Sources: [systemd service supervision](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html),
[Python signal handling](https://docs.python.org/3/library/signal.html),
[Razorpay duplicate/retry requirements](https://razorpay.com/docs/webhooks/best-practices).

## Local Verification

- Focused supervision, worker, financial, observability, Sentry, timing and CI
  launcher regression run: **211 passed, 17 subtests passed**. Twelve existing
  Sentry transaction-description deprecation warnings were reported.
- One new password-protected loopback-only PostgreSQL cluster verified the actual
  monitor aggregate query and read-only transaction, with unchanged jobs and no
  monitor heartbeat. It was stopped by test-fixture cleanup.
- Crash/restart and graceful-stop tests preserve one synthetic business effect;
  receipt selection leaves unrelated jobs untouched. Production/disabled/unbounded
  configuration guards stop before database or processing access.
- Whole-repository Ruff lint and format checks, the secret-hygiene scan, Bandit on
  changed runtime files, and patch whitespace checks passed.
- Both disabled unit examples were parsed and checked for approval conditions,
  bounded staging commands and restart controls. Native systemd execution was
  not performed on this Windows machine.
- External networking was blocked in the test process. No real monitoring
  destination, payment provider, Neon database or customer record was accessed.

## Acceptance Status

A private one-cycle monitor diagnostic has completed under separate staging-only
approval; no persistent service is activated. Ten offline tests passed using
temporary data, the real monitor/backend scrubber and
fake HTTP delivery. Its database access is read-only with an additional SQL guard.
Only one expected staging worker-stale alert can reach the approved Sentry ingest
endpoint; a one-use marker prevents repeat delivery attempts. It does not use the
optional alert webhook or activate a worker, heartbeat or persistent monitor.
The completed run used hidden staging-URL/Sentry-DSN entry, without saving values.
Its one-shot diagnostic transport is not a test of installed-service retry rules.
An ingest response alone does not prove event visibility or downstream notification
delivery; the user confirmation below supplies visibility evidence for this event.

The first separately approved staging sample stopped before any Sentry send: its
private SQL guard rejected the monitor's SQLAlchemy-compiled read-only transaction
command. No alert-attempt marker was created. The guard now permits only that
exact command, in addition to the existing approved reads. A regression test and
a new password-protected loopback PostgreSQL test passed; the latter verified
server-side read-only mode, one fake HTTP POST and unchanged empty inbox/heartbeat
tables. The disposable cluster was stopped. A fresh approval then authorized one
corrected staging cycle. It returned HTTP 200 for
`payments.razorpay_inbox_worker_stale`, environment `staging`, event
`6f7071a532234a0ea922df8124ccc550`. The user confirmed the exact Event ID in Sentry.
The user also confirmed receiving an email regarding this event. This completes
the one-cycle worker-stale event visibility and email-delivery check, not other
recipients/channels/rules, queue conditions, default transport retries or installed
monitoring.
Database access remained read-only; no worker, heartbeat, provider call, Render
change or saved credential was involved. No monitor remains running. Retain the
one-use alert marker and do not resend this completed diagnostic.

- Preparation review/commit/CI is complete at `6888e827`; GitHub Actions run
  `50772126095` passed and the production deployment job was skipped. No worker
  or monitor installation or activation is implied.
- One staging diagnostic received Sentry SDK acceptance. The user confirmed event
  `053ef3f7c26b4358b57e259f6097be39`; no separate webhook acceptance was reported.
  That diagnostic must not be resent. Event receipt does not test queue-condition
  alerts, destination notification rules, or a running monitor.
- The separately approved heartbeat-only staging lifecycle exercise passed using
  reviewed loop code at `6888e827`: graceful stop, forced stop, restart and owned
  heartbeat cleanup. The empty event/job tables stayed fenced and unchanged; no
  events or provider calls occurred, credentials were not saved, and Render
  settings were not changed. No test worker remains running. The private one-use
  marker is retained. This is a Windows parent/child harness result, not native
  service installation, restart-policy, event-processing or host-outage acceptance.
- Support-confirmed eligibility and a coordinated genuine TEST replay window.
- One-cycle worker-stale event visibility and its email notification are
  user-confirmed as above. Live delivery for other queue conditions, continuous
  monitoring and broader notification-rule/channel coverage remain pending;
  optional webhook delivery remains unconfirmed.
- Operator-approved native service installation/restart-policy and host-outage
  exercises. The bounded heartbeat harness above does not satisfy these gates.
- Separate approval of production connections, installation, activation and
  permanent worker/monitor hosting. Current staging guards must remain intact.
- Production cutover gates in [the acceptance checklist](staging-webhook-acceptance.md).
