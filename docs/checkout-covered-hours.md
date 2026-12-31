# Covered-Hours Checkout Preparation

This rule is prepared locally and **disabled by default**. It does not authorize
deployment, service activation, production changes, provider calls or payments.
The existing release remains unchanged until a separately approved rollout.

## Policy

The selected launch plan admits online checkout requests on weekdays:

- 12:00 inclusive to 14:00 exclusive IST.
- 17:00 inclusive to 21:00 exclusive IST.
- Saturday and Sunday are closed.

The backend uses its own aware UTC clock, converted to IST (UTC+05:30). Client
dates, device timezone, headers and request fields cannot open checkout.

`CHECKOUT_COVERED_HOURS_ENABLED=0` preserves existing behavior without reading the
clock. A later approved value of `1` applies the windows. While enabled,
`CHECKOUT_COVERED_HOURS_PAUSED=1` closes new checkout admission for absence or
holidays. Both example values remain `0`. Invalid enabled-policy values fail
closed; no holiday calendar or automatic availability schedule is installed.

## Scope

The rule runs before checkout business mutations and provider order creation in:

- Main `/payments/razorpay/orders`, including legacy/Firestore and FastAPI paths.
- The financial rewards/vouchers merchandise checkout service.
- Custom-design advance checkout.
- Custom-design balance checkout.
- Gift-voucher funding checkout.
- Savings/DigiGold checkout.

Closed/paused checkout returns HTTP 409 with a customer-readable message and the
normal request ID. This expected business denial does not generate a 5xx monitor
alert. Existing authentication, pricing, ownership, identity, reservation,
idempotency and provider validation still apply when admission is open.

Verification, refresh, webhook receipt, reconciliation and settlement do not use
this rule. They must continue to handle already-created payments outside the new
checkout windows, subject to all their existing guards and permissions. Closed
hours must not become a signature, amount/currency or financial-hold bypass.

Requests admitted before closing may finish afterward. Previously issued provider
orders can remain payable; this rule does not expire or cancel them, prevent
late capture, issue a refund or guarantee that no payment occurs after closing.
Browser/client copies of old checkout data cannot be revoked by this local rule.
Always-available receipt processing and an operating response remain required.

Read-only quotes, cart management, pending savings/voucher/balance requests,
manual cash confirmation and other admin work are not automatically closed.
This is not a blanket transaction or store-hours policy. Existing ready checkout
retries are denied at checkout entry while closed; use their existing protected
verify/refresh/reconciliation flows for recovery instead of creating another order.

## Acceptance Before Any Activation

1. Run isolated boundary and financial tests with fake providers and disposable
   databases. Check all six creation paths, weekday/weekend transitions, half-open
   closing boundaries, manual pause and malformed configuration.
2. Confirm closed admission makes no financial DML or provider calls, preserves
   authentication, and cannot be overridden by a client clock or body field.
3. Verify existing captured payments and duplicate callbacks still settle once
   while closed/paused for merchandise, vouchers, savings and custom designs.
   This is synthetic evidence, not a genuine provider delivery or ledger audit.
4. Complete the outstanding dependency audit and exact-commit CI. Current Pillow
   findings are not waived by this feature or by local test success.
5. Only after separate approval: deploy an exact reviewed staging artifact, test
   availability display/error handling with Flutter and verify the target. No
   provider/payment test or flag activation is implied by this document.
6. Separately approve production hosting, late-payment/outage handling, closure
   procedures, real configuration alignment and cutover. Do not activate this
   feature on production merely because tests pass.

Include both control values in the reviewed service-settings recovery inventory
at any later activation. Setting them on an older artifact without this rule does
not enforce checkout hours. No real service-settings or recovery file was edited
as part of this preparation.
