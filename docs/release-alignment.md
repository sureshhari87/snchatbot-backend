# Local Release Alignment Candidate

Status: local, uncommitted integration preparation only, prepared on 29 December
2026 UTC. No deployment, hosted database access/migration, provider operation,
replay or payment is authorized.
No existing branch was switched or changed.

## Source Lines

- Reviewed worker/monitor line: `e50083b0fad065e9061d3fdce7e3a7f1a920171a`.
- User-reported Render source: `23d196be8cd612910653f85797ce7aabc6ffa6cc`.
- Inspected app commit: `755634a649b1126131abdace31b82989dd78e44a` on
  `codex/release-gates-review-20261205`. The Flutter computer also has uncommitted
  changes, so the committed snapshot alone is not its tested release artifact.

The two backend lines are combined in a separate detached worktree with no merge
commit yet. A final commit SHA and exact-commit CI do not exist for this candidate.
Do not deploy an earlier SHA as though it included these combined changes.

## Preserved Behavior

- Catalogue draft list/import/edit contracts used by the admin app, with product
  permissions, private preparation records and generic-config visibility guards.
- Browser-origin protections, explicit CORS methods, Silver 999 validation,
  refund/dispute event precedence and PostgreSQL Decimal regression coverage.
- Webhook timing/profiling and the newer durable inbox, exact-receipt staging
  guard, worker/monitor preparation, read-only monitoring and backup/restore tests.

Worker implementation and staging entry guards remain identical to the reviewed
worker line. Dependencies, model definitions, database/configuration modules and
0043 migration are unchanged. Thirteen inherited migration comment changes were
checked for identical Python ASTs; they introduce no schema behavior change.
Existing security/deploy workflow rules and permissions remain unchanged. The
only CI execution-list change adds the draft PostgreSQL tests and the existing
continuous-loop test file to an isolated test step; duplicate inbox execution
introduced by the merge is removed.

The synchronous profiler applies to the synchronous webhook handler. It does not
replace durable receipt persistence or prove provider-observed acknowledgement
latency. Inbox and worker defaults remain disabled; no live switch was changed.

## Validation

| Completed Local Batch | Result | Limit |
| --- | --- | --- |
| Draft contracts/privacy, browser origins, Silver purity, adverse-payment ordering and profiling | 130 passed, six subtests passed, 75.49 seconds | Terminal receipt retained; its restricted temporary XML was not accessible afterward |
| Payment/auth/worker/Sentry preservation | 354 passed, one explicit local PostgreSQL skip, 17 subtests passed, 160.19 seconds | Not a full-suite or coverage run; the skipped case was exercised separately below |
| PostgreSQL drafts, inbox concurrency, read-only monitoring and queue restore | 42 passed, no skips, 461.82 seconds | Ten synthetic disposable clusters, not hosted data or provider delivery |
| Continuous-worker/read-only-monitor follow-up | 10 passed, no skips, 26.20 seconds | One additional local cluster; includes nine repeated cases and the formerly skipped case |

Ruff lint/format and source secret hygiene passed. Bandit passed using the
existing migration-directory exclusion, without a new waiver. Completed native
JUnit reports and local operator receipts are retained outside tracked source.
Do not add batch counts together as unique tests because the loop follow-up
repeats nine cases.

All eleven disposable clusters were checked for successful shutdown, zero
remaining pid files and zero synthetic password files. The local follow-up uses
a production-named scope against synthetic loopback data and a fake settlement
handler; it does not install or activate a production worker/monitor service.

Two full-suite attempts were stopped for runtime bounds, with last reported
progress of 23% and 26%. Neither is a full-suite or coverage pass. No assertion
failure was reported before either deliberate stop; that is not a pass for the
remaining cases. Their exact owned process chains were stopped and verified
absent. There is no fresh complete full-suite, coverage, Docker or exact-candidate
GitHub CI pass for this uncommitted candidate.

All test settings are synthetic; non-loopback Python networking is blocked.
PostgreSQL opt-in is confined to new password-protected loopback-only clusters,
not an installed service or a hosted database. No owner workbook/customer data
is used. The PDF parser was installed only in the separate test environment,
with no shared-development dependency or requirements-file change. A public
PyPI recheck on 29 December still reported Pillow 13.0.0, no 13.1.0 entry/files,
and no published non-yanked stable release at or above that identified fix.

## Flutter And Operations Limits

A second Firebase project is not required to finish offline Flutter work. Keep
`sona-jewellery-app` and existing user changes untouched. A later limited test-
account login against shared Firebase Authentication needs its own explicit
exception to the no-production-connections scope, verified target controls and
bounded approval. It must not be called fully isolated staging.

The primary-owner timed staging notification check passed on 28 December 2026:
event `de7df1546a004f348169a1526b066109` was accepted by Sentry at 13:29:52 UTC;
the user reported its matching email at 7:03 pm IST and acknowledgement was
observed by 13:34:36 UTC, within the 13:59:51 UTC deadline. This is user-confirmed
remote receipt, not independent mailbox inspection or production coverage.

Pillow dependency security, exact-candidate green CI, genuine durable Razorpay
acceptance, Flutter working-tree/device acceptance, always-on availability and
fresh live-data backup/cutover remain separate open gates. No hosted settings,
rules, secret values, permanent services or production resources were changed.
