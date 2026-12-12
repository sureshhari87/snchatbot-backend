# Monitoring And Sentry Setup

This backend supports three production monitoring layers:

- structured JSON logs in Hugging Face logs
- optional webhook alerts for urgent operational events
- optional Sentry error and performance monitoring

## Hugging Face Variables And Secrets

Add these in Hugging Face Space settings.

Use Secrets for:

```text
SENTRY_DSN=<your-sentry-python-project-dsn>
MONITORING_WEBHOOK_URL=<your-alert-webhook-url>
```

Use Variables for:

```text
SENTRY_RELEASE=snchatbot-backend-production
SENTRY_TRACES_SAMPLE_RATE=0.05
SENTRY_PROFILES_SAMPLE_RATE=0
SENTRY_SEND_DEFAULT_PII=0
MONITORING_WEBHOOK_TIMEOUT_SECONDS=5
ALERT_ERROR_THRESHOLD=5
```

Keep `SENTRY_SEND_DEFAULT_PII=0` unless you have a documented privacy reason and consent flow.

## What Gets Sent To Sentry

The app captures:

- unhandled application exceptions
- HTTP 5xx exceptions
- an admin-triggered test message
- FastAPI and Starlette request/performance data when Sentry is configured

Before sending manual event context, the app filters obvious sensitive keys such as:

- `authorization`
- `cookie`
- `password`
- `access_token`
- `refresh_token`
- `api_key`
- `database_url`
- `dsn`

## Admin Verification

After setting `SENTRY_DSN`, restart the Space and check logs for:

```text
monitoring.sentry_configured
```

Then log in as admin and call:

```text
POST /admin/alerts/test
```

Expected responses:

```text
Monitoring alert sent (webhook=true, sentry=true)
Monitoring alert sent (webhook=false, sentry=true)
Monitoring alert sent (webhook=true, sentry=false)
Monitoring alert not accepted; monitoring may be disabled or unavailable
```

Check Sentry separately to confirm receipt; SDK acceptance alone does not establish delivery.

## Health And Readiness

Use these endpoints for uptime checks:

```text
GET /health
GET /ready
GET /dependencies
```

Use `/health` for a simple process check.

Use `/ready` for production readiness because it validates database connectivity and required schema tables.

Use `/dependencies` to inspect optional services:

- email
- OMS
- LLM
- monitoring

## Recommended Sentry Alert Rules

Create alert rules in Sentry for:

- new issue created in production
- more than 5 errors in 10 minutes
- HTTP 500 errors on auth, chat, order, or admin routes
- p95 transaction duration above your latency target
- repeated OMS failure events after OMS is enabled

## Operational Checks

Daily during MVP testing:

- check `/ready`
- check Hugging Face logs for `error.unhandled`
- check Sentry new issues
- check `/admin/metrics`
- check `/admin/integrations/events?service=oms` after order integration work

Before each production release:

- confirm `SENTRY_DSN` is configured
- confirm `SENTRY_SEND_DEFAULT_PII=0`
- run `POST /admin/alerts/test`
- run live API smoke tests
- confirm database backup exists


## SDK compatibility and clean builds

`requirements.txt` pins `sentry-sdk[fastapi]==2.66.1`, matching the tested logging,
error and transaction-envelope contracts. Do not remove the pin during a release.
SDK 3 changes logging constructor arguments, removes transaction hooks and changes
privacy controls; it requires a separate migration and privacy acceptance review.

If startup fails with an unexpected `sentry_logs_level` argument after the staging
database preflight passed, confirm the deployed commit contains this dependency
pin and rebuild the image. Do not disable monitoring or weaken the scrubbers to
work around it. No database migration or Sentry secret change is needed.

`tests/test_sentry_dependency_contract.py` checks the deployment pin and installed
logging behavior. `tests/test_sentry_sdk_integration.py` validates actual serialized
envelopes with an in-memory transport, without sending customer data or network calls.

## Acceptance, diagnostics and privacy

`POST /admin/alerts/test` retains its info-level default and message response shape.
Use `POST /admin/alerts/test?severity=error&flush=true` for an authenticated,
explicit error diagnostic with an SDK flush timeout of two seconds. Normal
requests and payment alerts never flush. The legacy `sentry=true` response means
SDK acceptance (a nonempty event ID), **not confirmed remote delivery**. Flush
completion also does not prove delivery. Correlate `sentry_event_id` in
`monitoring.sentry_capture_result` logs with the event in Sentry.

Important payment alerts forward once per alert call to Sentry, independently of
the monitoring webhook. Sentry metadata uses closed vocabularies and bounded
numeric measurements; identifiers, customer contact details, credentials, OTPs,
raw payloads and free text reasons are excluded. The external webhook retains
its existing payload and boolean return contract. Repeated operational alerts
are not globally deduplicated: separate failures must remain visible.

Separate error and transaction hooks remove request bodies, headers, URLs,
query strings, exception values, locals, breadcrumbs and arbitrary contexts.
Transactions retain trace/span IDs, parent relationships, start/end timestamps
(and therefore durations), allowlisted operations and status values. Span data,
SQL parameters and descriptions are excluded. Transaction names are retained
only when their source is `route` and they exactly match a registered application
route template; other names become `<unresolved route>`.

Dynamic sampling context is omitted because the SDK moves it into envelope
headers after sanitization. `trace_propagation_targets=[]` disables automatic
outgoing Sentry trace/baggage injection. This intentionally sacrifices downstream
trace continuity and dynamic sampling metadata. Application code must not
manually forward incoming baggage or call SDK header-generation APIs for outbound
requests; propagation targets govern SDK integrations, not manually copied headers.

The installed SDKs (2.66.1 in `.venv`, 2.71.0 in `.venv-neon-test`) own exception deduplication through their default
`DedupeIntegration`, including reset after a `before_send` rejection. Sanitizers
never mark exception objects as delivered. The `snchatbot` structured logger is
excluded because explicit capture already owns these events. Other ERROR logs
remain enabled with sanitized messages, as do manual and framework exception
capture. An operational payment message and a subsequent HTTP exception can be
distinct signals; structured logging does not emit another copy of either.

Trace sampling remains 5% by default, profiling remains disabled by default,
and default PII collection remains off. `tests/test_sentry_sdk_integration.py`
uses the installed SDK with an in-memory transport and serializes full envelopes
without network access. It checks errors, transactions, spans, route validation,
baggage, outgoing HTTPX headers, logging, deduplication retry and webhook contracts.
