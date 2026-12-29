# Flutter Staging Acceptance Handoff

Use this task on the Flutter development computer. Start with the target audit and
offline tests only. This document is not approval for deployments, production
connections/changes, service activation, provider calls or new payments.

## Task For Codex

Inspect the current `sona_jewellery_app` checkout and its existing tests before
editing anything. Preserve uncommitted user changes. Do not assume that the clone
on the backend computer is the latest Flutter release. Record the app branch and
commit actually tested; do not switch branches or pull over local edits blindly.

Reviewed worker source is `e50083b0fad065e9061d3fdce7e3a7f1a920171a` on
`codex/webhook-inbox-20261217`. Six validation jobs passed; its dependency audit
failed on Pillow, and isolated container staging plus production deployment were
skipped. Do not reuse an earlier green result for a newer candidate.

A separate local integration candidate now combines that worker line with the
user-reported Render feature source `23d196be8cd612910653f85797ce7aabc6ffa6cc`,
preserving the catalogue draft APIs required by the current admin app. It remains
uncommitted and unpushed, with no new release SHA or exact-candidate CI result.
See [Release Alignment](release-alignment.md). The running Render artifact was
not freshly verified by these offline tests. Record the exact app/diff and backend
artifacts before later connected acceptance; do not use a stale approval pin.

The inspected GitHub app branch is `codex/release-gates-review-20261205`, commit
`755634a649b1126131abdace31b82989dd78e44a`. Existing committed-snapshot CI passed
startup/session, billing, release-configuration and public-page workflows.
Catalogue checks stopped at one studio-test interpolation lint; later steps were
skipped. The Flutter computer's uncommitted changes are not validated by those
results. Its offline dependency setup passed, analysis/tests were interrupted,
and all 13 device cases remain NOT RUN. Main checkout already uses FastAPI.

Staging API: `https://snchatbot-staging.onrender.com`.

Known backend evidence includes TEST payment failure/success, staging schema
`0043_webhook_inbox`, bounded heartbeat stop/restart/cleanup, and one read-only
monitor event visible in Sentry with user-confirmed email delivery. These do not
prove on-device Flutter behavior, continuous monitoring or genuine inbox replay.
The latest focused local backend run had 295 passes, one skip and 29 subtests;
a separate local PostgreSQL follow-up had 39 passes with no skips and exercised
that skipped monitor case. These are scoped runs, not a fresh full-suite,
coverage, provider-delivery or Flutter acceptance result. The security blocker
prevents promotion; it does not prevent this target audit and mocked app testing.

## Historical Backend Computer Checkpoint

These are read-only observations of the backend computer's local clone, not a
review of the latest app on the Flutter computer. They were captured earlier and
were not refreshed during this handoff update. No Flutter files were edited,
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
- A second Firebase project is not required for offline analysis/mocked tests.
  Preserve the existing `sona-jewellery-app` setup. Later shared Firebase Auth
  use by designated test accounts requires explicit bounded approval as an
  exception to no-production-connections; it is not fully isolated staging.
  Verify all other active targets first. Do not change projects, rules, roles,
  App Check, email verification or TLS settings to make tests pass.
- Previously supplied staging readiness reported Firestore commerce disabled;
  this is not a fresh running-configuration check. Do not copy older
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
flutter analyze --no-pub
flutter test --no-pub --concurrency=1
```

Offline locked dependency setup has already passed on the Flutter computer. Do
not rerun resolution or change its lockfile blindly. If a reviewed dependency
repair is necessary, use the existing offline/lock-enforced procedure and report
missing cached packages rather than silently falling back to network resolution.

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
- Do not substitute the custom-design webhook for the main checkout webhook.
  The custom-design handler can acknowledge an unrelated payment with HTTP 200
  and status `ignored`; that does not pass regular checkout/inbox acceptance.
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

Use this sanitized return template; do not fill untested cases with PASS:

```text
App branch and full SHA:
Device/platform:
Approved staging API and backend artifact:
All-client/Firebase target audit: PASS / FAIL / NOT RUN
Production fallback excluded: YES / NO / UNKNOWN (stop on NO or UNKNOWN)
flutter analyze:
Mocked flutter test:
Cold start/session restore: PASS / FAIL / NOT RUN
Actual token expiry/renewal: PASS / FAIL / NOT RUN
Logout and account isolation: PASS / FAIL / NOT RUN
Customer/admin separation: PASS / FAIL / NOT RUN
Catalogue, prices and approved non-payment flows: PASS / FAIL / NOT RUN
Timeout/offline/error behavior: PASS / FAIL / NOT RUN
Real provider/payment actions: NOT RUN under this handoff
Changed files and reproduction notes:
Remaining blockers:
```
