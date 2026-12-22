# Flutter Staging Acceptance Handoff

Use this task on the Flutter development computer. Start with the target audit and
offline tests only. This document is not approval for deployments, production
connections/changes, service activation, provider calls or new payments.

## Task For Codex

Inspect the current `sona_jewellery_app` checkout and its existing tests before
editing anything. Preserve uncommitted user changes. Do not assume that the clone
on the backend computer is the latest Flutter release. Record the app branch and
commit actually tested; do not switch branches or pull over local edits blindly.

Backend reference: `codex/webhook-inbox-20261217`, commit
`037b158fb39c3b4310a4c52d61a9e6dff38e6456`. All eight CI validation jobs passed and
Production Deploy was skipped. That commit records acceptance evidence; it was
not deployed to Render or Hugging Face. Do not infer the running backend revision
from the GitHub branch head.

Staging API: `https://snchatbot-staging.onrender.com`.

Known backend evidence includes TEST payment failure/success, staging schema
`0043_webhook_inbox`, bounded heartbeat stop/restart/cleanup, and one read-only
monitor event visible in Sentry with user-confirmed email delivery. These do not
prove on-device Flutter behavior, continuous monitoring or genuine inbox replay.

## Backend Computer Checkpoint

These are read-only observations of the backend computer's local clone, not a
review of the latest app on the Flutter computer. No Flutter files were edited,
no pull/reset was run, and no app/provider connection was started.

| Check | Observation | Consequence |
| --- | --- | --- |
| Flutter/Dart commands | Not found in this computer's PATH | `flutter analyze`, `flutter test` and on-device checks have not been run here |
| Local app checkout | `feature/snchatbot-api-wiring`, HEAD `dc0729190a87ae95b297b9f6c22b888642eb29f8`, with existing uncommitted changes | Preserve those changes; inspect the current checkout on the Flutter computer independently |
| Sona API target | `lib/services/snchatbot_api.dart:131` reads `SNCHATBOT_API_BASE_URL` and defaults to the HF production URL | The staging build needs an explicit verified override |
| Other data clients | Default `FirebaseFirestore.instance` appears in cart, wishlist, catalogue, profile-related services and order screens | A Sona URL override alone does not isolate these clients; verify their Firebase target before launching |
| Checkout client | This local `lib/screens/checkout_screen.dart:224` calls Cloud Functions `createRazorpayOrder` | Inspect the current app's authoritative payment adapter and target; do not invoke this legacy clone's checkout or copy it over newer code |
| Render control-plane observation | A read-only hosting inspection showed staging Live at `23d196b` | This was not a deployment performed or approved by this handoff; verify the current running release before acceptance |

Do not treat the local app observations above as proof of defects in the latest
Flutter release. Return the other computer's actual app SHA and target audit first.

## 1. Audit Targets Before Running The App

- Locate every API client, base URL, Firebase configuration, Firestore instance,
  payment adapter, deep-link target and environment/build flag in the current app.
- The available local clone uses `SNCHATBOT_API_BASE_URL` in `SnChatbotApi`. Verify
  that name in the current checkout. Setting it alone does not prove other
  clients, Firestore or payment flows have switched to staging.
- Stop before running the app if any workflow can contact production. Report the
  exact code/config locations without printing credential values. Do not silently
  fall back to production when staging is unavailable.
- Verify the approved staging Firebase project and test identities. Do not change
  Firebase projects, Firestore rules, roles, App Check, email verification or TLS
  settings to make tests pass. Ask for approved configuration if it is missing.
- Current staging reports Firestore commerce disabled. Do not copy the older
  Firestore-authoritative checkout instructions as the current contract. Inspect
  the app and approved staging API contract instead.
- Do not put database URLs, service-account JSON, Sentry backend credentials,
  Razorpay secrets, SMS credentials or OpenAI keys in Dart defines or app files.

## 2. Run Offline Checks

First verify that the tests use mocks and do not call real identity, SMS, email,
LLM, payment or customer-data services. Then use the existing toolchain:

```powershell
git status --short --branch
git log -1 --format="%H%n%s"
flutter pub get
flutter analyze
flutter test
```

Identify test gaps before changing runtime code. Add focused regression tests for
any reproduced bug, using existing project patterns. Keep edits limited to app
integration/session behavior and associated tests; do not redesign the app or
change financial rules. Report untestable checks as pending, not passed.

## 3. Request Approval For On-Device Staging Checks

After the target audit and offline results, obtain approval on the Flutter
computer for the specific staging accounts and allowed actions. The following
launch command is only for after all clients/targets are verified:

```powershell
flutter run --dart-define=SNCHATBOT_API_BASE_URL=https://snchatbot-staging.onrender.com
```

Preserve any other existing approved build configuration required by the current
project. Do not invent flags or replace the production release configuration.
Use the public HTTPS API from either computer; localhost on the backend computer
is not the Flutter computer's localhost. No tunnel or shared Wi-Fi is needed for
this public staging URL.

## 4. Execute The Approved Acceptance Cases

| Case | Required Evidence |
| --- | --- |
| Firebase bridge | Approved Firebase identity exchanges through `/auth/firebase`; protected Sona calls use Sona tokens, not a Firebase token as the bearer token |
| Cold start | Force-stop/reopen restores the intended identity and protected state; no repeated signup/login prompt while the session remains valid |
| Actual access-token expiry | Wait past the real expiry without changing the device/server clock or shortening server settings; one protected action recovers correctly through the existing refresh/bridge policy |
| Concurrent expiry | Simultaneous protected requests share renewal work; there is no refresh storm, token overwrite race or infinite retry loop |
| Refresh failure | Mock first: invalid/revoked refresh is handled safely; network timeout is not treated as successful login or retried indefinitely |
| Explicit logout | Secure Sona credentials and intended Firebase app session are cleared; reopening cannot silently restore the logged-out identity |
| Account isolation | Customer B cannot see customer A's cart, wishlist, chat history, addresses, orders or cached identity |
| Permission separation | A valid staging customer gets `/admin/capabilities` 403; authorized staging admin behavior is tested only with its separately approved identity |
| Catalogue and prices | Products/images and displayed authoritative prices load; missing/unavailable prices are not represented as free products |
| Wishlist/cart | With staging-write approval, add/change/remove survives app restart and does not create duplicates or mix customers |
| Delivery | With approved fixtures, supported/unsupported PIN and stock-readiness outcomes are displayed correctly; no invented delivery policy or bypass |
| Profile/history/orders | Approved staging data loads; existing orders can be viewed without calling payment verification, cancellation, refund or financial-posting endpoints |
| Offline/error recovery | Mock timeout/offline/401/403/409/422/500 paths first; UI retains coherent state and retry does not duplicate mutations |

Reload alone does not verify expiry renewal. Do not log tokens to prove storage or
refresh. Inspect expiry only locally if needed, without printing the token, and
record sanitized endpoint statuses/request IDs rather than credentials.

## 5. Keep Cost And Payment Gates Closed

- No new Razorpay order, checkout, payment, capture, verification replay, refund,
  webhook resend, voucher redemption or reward/savings posting is authorized.
- Mock those paths for now. Genuine replay is awaiting Razorpay Support and a
  separately coordinated window; do not substitute locally signed events.
- OnHand OTP SMS, transactional emails, live LLM/image generation and any other
  potentially billed or externally delivered action require separate approval,
  a controlled test recipient and an agreed limit. Use mocks first.
- Support forms may notify staff or customers. Do not submit real callback,
  appointment, complaint or custom-order requests without approval of their
  staging destinations and side effects.
- Do not change backend flags, secrets, migrations, hosting, monitoring services
  or production configuration as part of this Flutter acceptance task.

## 6. Return A Sanitized Report

Report the app commit, device/platform, approved public staging API URL, relevant
public Firebase project identifier, offline test results, each case's PASS/FAIL/
NOT RUN status, reproduction steps, affected file/line references and remaining
blockers. Never include auth headers, tokens, passwords, database URLs, customer
contact/address data or service-account JSON. Redact screenshots and logs.

Finish with focused changes and test results, not a production-readiness claim.
Commit, push, release builds and deployment require separate instructions. Actual
payment acceptance, installed worker/monitor operation, fresh backup/restore and
production cutover remain separately gated.
