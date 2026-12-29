# Checkout webhook response timing

## Status

Prepared locally only. This patch does not deploy, change provider configuration,
replay events, create payments, or run migrations. Staging rollout requires
separate approval. Production remains unchanged.

The failed-payment state test for staging order 23 passed on 17 December 2026.
Receipt/duplicate logs alone did not establish the webhook's HTTP response time.

## Local Verification

- 261 isolated regression tests passed, plus 17 subtests, in 45.92 seconds.
  This includes 13 timing/wiring tests, observability and security checks,
  checkout atomicity, normal order handling, financial APIs and TEST providers.
- The launcher supplied synthetic test settings and an isolated SQLite database,
  disabled dotenv, migrations and external providers, and blocked outbound
  networking. It did not inherit service credentials or production database URLs.
- Ruff lint passed for the three changed Python files.
- One existing httpx2 raw-upload deprecation warning remains in the request-size
  test; it is not a test failure and was not changed by this patch.
- No provider delivery was triggered, no new payment was created, and no GitHub
  push, staging deployment or production change has been performed.

## Measurement

`payments.razorpay_webhook_response` logs only POST requests to
`/payments/razorpay/webhook`. It records the status code and elapsed time from
entry into the application middleware until the final response body has been
handed to the ASGI server. It does not inspect request bodies, signatures,
credentials, cookies, or payment/customer fields. Other routes are unchanged.

The timer includes request-ID/security middleware, endpoint processing,
transaction commit, response serialization, and application response sending.
It stops before background tasks that run after the final response. Incomplete
responses are recorded as incomplete and never classified as timely success.
Logging errors do not cause a payment retry or alter response bytes.

Fields:

- `status_code`: observed response status; omitted by the existing JSON logger
  if no response started.
- `duration_ms`: application elapsed time, rounded to two decimal places.
- `response_complete`: final body send completed successfully.
- `application_ack_within_deadline`: complete 2xx response with unrounded
  application elapsed time below 5000 milliseconds.
- `request_id`: bounded correlation ID from the response or request state.
- `render_request_id`: bounded `Rndr-Id` correlation value, when present.
- `timing_scope`: always `application_response_send`.

This is not Razorpay-observed end-to-end latency. It excludes time spent before
the application receives the request, platform/proxy queuing and network transit
after handing the response to the ASGI server. A fast application result is
necessary but not sufficient evidence of a timely provider acknowledgement.

Razorpay documents a 2xx response deadline of five seconds and delivery retries
in its [webhook setup guide](https://razorpay.com/docs/webhooks/setup-edit-payments).

[Render's logging guide](https://render.com/docs/logging) documents `Rndr-Id`
correlation and platform HTTP request logs, with HTTP request logs requiring a
Pro workspace or higher. Do not upgrade just for this patch; the application log
is independent of that feature.

## Staging verification after approval

1. Review isolated test and lint results, commit only reviewed files, and obtain
   approval for the exact GitHub commit and the existing Render staging service.
2. Do not deploy to Hugging Face, switch databases, run migrations, change
   webhook secrets or enable the HF TEST webhook.
3. A harmless GET/unsigned signature rejection does not prove timing for a
   genuine captured-payment finalization. Correlate a separately approved TEST
   delivery using request IDs and the provider order/payment receipt log.
4. For each delivery capture this timing event, the HTTP result and the business
   result (updated, finalized or duplicate). Never substitute a fast duplicate
   delivery for the first delivery's processing-time evidence.
5. Investigate non-2xx, incomplete or over-budget responses before proceeding.
   If finalization is slow, measure the bottleneck and consider a durable inbox
   and worker; do not move financial processing into an untracked background task
   or acknowledge before durable receipt.
6. Even with good application timing, keep provider-observed timing unverified
   until gateway or platform evidence supports it. Repeat stock/cart/reward
   checks after any separately approved successful TEST checkout.

## Historical Reviewed-Release Integration: 19 December 2026

This candidate adds the timing middleware from 31c792916f2707f2d09c855fff4cceef99270008 to reviewed release 1493038413e73819b23e22b22f74f923b2bc1bfa.

The middleware measures application time through the final ASGI response send. It does not measure upstream proxy or network delays and cannot prove the acknowledgement time observed by Razorpay. Signature validation, payment processing and database commit still complete before acknowledgement.

The reviewed release's refund/dispute ordering, browser-origin protections, private catalogue safeguards and Silver 999 support remain in the baseline. No deployment, provider call, payment or settings change is part of this local integration.

Validation evidence is saved alongside the candidate in tests.safe.json and tests.log. Read the final test receipt before using this candidate. The previous branch's CI result does not validate this combined candidate.
