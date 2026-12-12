# Render Free staging with existing Neon

This is a separate staging backend; Hugging Face production is unchanged.
Do not create a Render database, paid disk or paid web service. Do not import the
legacy `.env.staging.example`, which is not configured for this deployment.

## Update an existing service

If `snchatbot-staging` already exists, open that existing web service. Do not
choose New > Blueprint to update it: a new Blueprint can create another service
with a suffix and a different URL. Do not delete either service while diagnosing
a failed deployment.

Check the service's repository, branch, Docker Command and deployed commit before
deploying. Local edits are not on GitHub until committed and pushed. The original
`codex/fastapi-commerce-migration` branch can lag behind reviewed integration
branches; a Blueprint sync against an old branch does not deploy newer local work.
Keep automatic deploys off and promote only an explicitly reviewed staging commit.

The reviewed staging release branch for this update is
`codex/render-staging-firebase-20261212`. On the existing staging service, keep
Auto-Deploy disabled, select this branch, preserve the dedicated staging settings,
and verify the exact commit before a manual deployment. Do not update Hugging
Face, GitHub `main`, or the failed duplicate service for this step.

Commit `f79075a` supports staging schema revisions only through
`0041_customer_profiles` and does not contain the Firebase staging opt-in below.
A database at `0042_b2c_gst` needs a reviewed release containing that revision's
schema checks. Do not downgrade or stamp the database, enable automatic migrations,
or bypass the staging guard to run the older commit.

If deployment stops during `read-only staging schema/catalogue check`, the Docker
build has already succeeded. Confirm the selected Neon staging database/role,
supported schema revision, required tables and nonempty catalogue. This deliberately
redacted log does not identify which condition failed. A timeout or authentication
failure requires checking the connection separately. Never post connection URLs.

Recheck the original service's `/ready` independently of a failed duplicate. A
working original service does not prove the duplicate has identical settings.
Do not change Flutter's backend URL to the failed service.

## Create a service only when none exists

In Render use New > Blueprint. Connect GitHub repository
`sureshhari87/snchatbot-backend`, branch `codex/render-staging-firebase-20261212`
(not master/main), and Blueprint path `render.yaml`.

Verify the preview creates ONE new web service, `snchatbot-staging`, on the FREE
plan with no databases or disks. Do not attach an existing production service.
Automatic deployments are off; deploy reviewed commits manually.

Enter these only in Render's private settings:

| Setting | Value |
| --- | --- |
| `DATABASE_URL` | Neon project `snchatbot-production`, branch **staging**, database `snchatbot_staging`, role `staging_owner`: DIRECT PostgreSQL URL, pooling OFF, TLS enabled. |
| `STAGING_NEON_HOST` | Only the hostname from that same URL, `ep-...neon.tech`, without protocol, credentials, port or path. |

Render generates `SECRET_KEY`. Preserve it across restarts. The launcher checks the
role/database, independently entered hostname, existing schema and nonempty catalogue.
Still confirm the BRANCH in Neon; database/role names cannot prove branch identity.
Direct connections are intentional for this single-worker staging guard.
No migration/reset/import runs. Existing backend initialization still runs after preflight.

If using New > Web Service instead of Blueprint, select Docker, Free, the same
repo/branch, Dockerfile `./Dockerfile`, health path `/ready`, and Docker Command:

```text
python scripts/render_staging.py
```

Add the two settings above plus `APP_ENV=staging`, `PORT=10000`, and a unique random
32+ character `SECRET_KEY` through the private dashboard. Keep `SMS_OTP_ENABLED=0`
and `LLM_ENABLED=0` initially. Do not use the Dockerfile's default command for staging.

If Render requests a card or paid upgrade, stop. A stored payment method can allow
usage-overage charges; without one, applicable limits suspend services/builds.

## Verify readiness

Use the ACTUAL HTTPS URL Render assigns, not an example hostname.
Open `/ready`: require HTTP 200, `status=ok` and database status `ok`.
Then check `/products?limit=50&in_stock_only=false` for the existing catalogue.
Share only the public URL and redacted error text, never credentials or database URLs.
If the guard refuses startup, check the staging URL, hostname and schema privately.
Do not bypass the guard or migrate production to clear a staging error.

## Enable providers after readiness

Enter these in Render Environment, never GitHub or Flutter:

- OTP: `SMS_OTP_ENABLED=1`, `ONHANDSMS_USERNAME`, rotated `ONHANDSMS_PASSWORD`,
  and the SAME `PHONE_AUTH_PEPPER` used for this staging database. A new pepper
  per deploy changes phone identity. The launcher supplies the tested HTTPS POST/form
  mapping, sender and DLT template. Real SMS consumes credits.
- Payments: `RAZORPAY_KEY_ID=rzp_test_...`, `RAZORPAY_KEY_SECRET`, and a dedicated
  32+ character `RAZORPAY_WEBHOOK_SECRET`. Live key IDs are rejected.
- AI: follow `docs/staging-payment-ai-verification.md` after preparing the approved
  provider/model/key and usage budget. Free hosting does not make API calls free.

Redeploy after editing secrets and check `/ready`. Configuration loaded does not prove
actual provider access. Keep the provider enable flags aligned in `render.yaml` before
later Blueprint syncs, which can reapply their initial disabled values.
Do not add Firebase service-account credentials or Hugging Face production secrets.

### Optional Firebase sign-in to Sona

The default remains disabled. After a reviewed staging-only deployment containing
this opt-in, set the following **non-secret** setting on the staging service:

```text
STAGING_FIREBASE_AUTH_ENABLED=1
```

Changing `FIREBASE_AUTH_ENABLED` alone does not opt in. The launcher derives that
flag from the staging setting. It reuses the existing reviewed client project
`sona-jewellery-app`; if `FIREBASE_PROJECT_ID` is supplied, it must match. This
uses the same Firebase identity project as the client, not a newly isolated
Firebase test project. Use designated test accounts only.

The launcher pins Google's public signing-certificate endpoint and requires
`email_verified=true` for email-based ID tokens. Phone-only ID tokens still work.
Firebase email verification is separate from Sona/Brevo email verification.
There is no service-account key requirement for this existing JWT-verification
path. The launcher removes `FIREBASE_SERVICE_ACCOUNT_JSON`,
`FIREBASE_SERVICE_ACCOUNT_PATH`, `GOOGLE_APPLICATION_CREDENTIALS`, and
`FIREBASE_AUTH_EMULATOR_HOST` from the child environment; it does not read those
files or change the dashboard's stored secrets.

The staging DB/role/host checks, disabled migrations, disabled bootstrap admin,
and disabled Firestore commerce remain enforced. Firebase claims do not grant
SQL admin rights. An admin must already have the admin role in the staging SQL
database; a new Firebase-linked Sona customer is not automatically an admin.

After that separate deployment is approved:

1. Confirm `/ready` reports Firebase auth as `configured`. This is configuration
   evidence only, not proof of a successful Google token verification.
2. Keep the local admin origin `http://localhost:7357` and confirm browser network
   requests target `https://snchatbot-staging.onrender.com`, not Hugging Face or
   another computer's localhost.
3. Sign in privately with a designated verified Firebase test account. The client
   sends its Firebase **ID token** to `POST /auth/firebase` and uses the returned
   Sona access token for subsequent API requests. Never paste tokens into chat.
4. Require `/admin/capabilities` to reject customer tokens with 403 and accept
   only an existing staging SQL admin. Check session restoration separately.

Do not run data-changing UI tests until the admin is confirmed to use the staging
API for those writes, rather than direct production Firestore calls. A preview
URL, localhost, or this backend toggle does not isolate the client's Firebase
resources. Keep Firestore commerce, push delivery and real payment actions off.

To stop new Firebase exchanges, set `STAGING_FIREBASE_AUTH_ENABLED=0` and restart
the staging service. Existing Sona tokens are not automatically revoked by that
toggle; use the normal staging logout/revocation flow when needed. No migration,
reset or production change is needed. A future Blueprint sync may restore the
manifest's safe default of `0`; review the opt-in deliberately.

In Razorpay TEST mode use the actual staging HTTPS URL plus
`/payments/razorpay/webhook`, with the same dedicated test webhook secret. Verify
signature rejection, duplicate captures, late failures and resulting order/stock state.

## Connect the phone

Replace the example with the real deployed URL:

```powershell
flutter run -d ZA222PH329 --disable-dds --dart-define=SNCHATBOT_API_BASE_URL=https://YOUR-ACTUAL-STAGING-HOST.onrender.com
```

No ADB reverse is needed for HTTPS. Preserve app data; stop on a signing mismatch.
Sign out and back in if the old local JWT is rejected. Use staging users and test payments.

Free Render sleeps after 15 idle minutes; wait for `/ready` before OTP/checkout/webhook
tests. Local files are ephemeral: use Neon and Cloudinary, not SQLite. Free Render blocks
SMTP ports, so email verification requires a separately configured HTTPS email provider.
Phone OTP is separate. Free hosting does not guarantee production availability.

## References

- https://render.com/docs/blueprint-spec
- https://render.com/docs/free
- https://render.com/docs/configure-environment-variables
- https://render.com/docs/health-checks
- https://firebase.google.com/docs/auth/admin/verify-id-tokens#verify_id_tokens_using_a_third-party_jwt_library
