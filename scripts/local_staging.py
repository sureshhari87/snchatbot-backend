"""Operator-run local staging. No production credentials, settings or data are used."""

import getpass
import json
import os
import secrets
import socket
import subprocess  # nosec B404 - local executables, shell=False, output suppressed
import sys
import tempfile
import time
import warnings
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import urlopen

REPO = Path(__file__).resolve().parents[1]
DATABASE = "snchatbot_staging"
ROLE = "staging_owner"
REVISION = "0019_push_outbox"
SAVINGS_REVISION = "0024_savings_hold_review"
CUSTOM_DESIGNS_REVISION = "0026_custom_design_advances"
FINANCIAL_REVISION = "0029_voucher_funding"
CATALOGUE_REVISION = "0030_catalogue_extras"
INBOX_REVISION = "0031_inbox_broadcast"
BALANCE_REVISION = "0032_custom_design_balances"
DELIVERY_DRAFT_REVISION = "0033_delivery_drafts"
REFERRAL_REVISION = "0034_referrals"
REVIEW_PURCHASE_REVISION = "0035_review_purchase"
REVIEW_PHOTOS_REVISION = "0036_review_photos"
BILLING_RECEIPTS_REVISION = "0037_billing_receipts"
BILLING_DOCUMENTS_REVISION = "0038_billing_documents"
ORDER_CANCELLATIONS_REVISION = "0039_order_cancellations"
PURCHASE_IDENTITY_REVISION = "0040_purchase_identity"
CUSTOMER_PROFILE_REVISION = "0041_customer_profiles"
B2C_GST_REVISION = "0042_b2c_gst"
WEBHOOK_INBOX_REVISION = "0043_webhook_inbox"
ACCOUNT_DELETION_REVISION = "0046_deletion_receipt"
WEBHOOK_INBOX_TABLES = {"razorpay_inbox_events", "razorpay_inbox_jobs", "razorpay_inbox_workers"}
B2C_GST_TABLES = {"billing_tax_approvals", "billing_invoice_adjustments", "billing_supply_events"}
BILLING_RECEIPT_TABLES = {"billing_receipts", "billing_receipt_audit"}
BILLING_DOCUMENT_TABLES = {"billing_documents", "billing_document_audit", "billing_series"}
REFERRAL_TABLES = {
    "referral_codes",
    "referral_applications",
    "referral_outcomes",
    "referral_credits",
}
CATALOGUE_TABLES = {
    "recently_viewed_products",
    "catalogue_home_layout",
    "catalogue_campaigns",
    "catalogue_campaign_recipients",
    "catalogue_content_audit",
}
FINANCIAL_TABLES = {
    "reward_accounts",
    "reward_entries",
    "gift_vouchers",
    "gift_voucher_entries",
    "reward_voucher_holds",
    "financial_reservations",
    "financial_reservation_events",
    "voucher_funding",
    "voucher_funding_events",
    "financial_checkout_attempts",
}
CUSTOM_DESIGNS_TABLES = {
    "custom_designs",
    "custom_design_quotes",
    "custom_design_decisions",
    "custom_design_audit",
    "custom_design_checkouts",
    "custom_design_advances",
    "custom_design_holds",
}
SAVINGS_TABLES = {
    "savings_schemes",
    "savings_payments",
    "savings_entries",
    "savings_gold_rates",
    "savings_audit",
    "savings_checkout_attempts",
    "savings_payment_resolutions",
    "savings_holds",
    "savings_hold_decisions",
}


def validate_url(value):
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ValueError("Use a direct TLS PostgreSQL connection URL")
    host = parsed.hostname or ""
    if not host.endswith(".neon.tech") or "-pooler" in host or parsed.port not in {None, 5432}:
        raise ValueError("Use the direct, non-pooled Neon endpoint")
    if unquote(parsed.username or "") != ROLE or unquote(parsed.path) != "/" + DATABASE:
        raise ValueError("Only staging_owner / snchatbot_staging is accepted")
    if not parsed.password or parsed.fragment:
        raise ValueError("The staging connection URL is incomplete")
    query = parse_qs(parsed.query, keep_blank_values=True)
    if set(query) - {"sslmode", "channel_binding"} or any(len(v) != 1 for v in query.values()):
        raise ValueError("Unexpected connection options")
    if query.get("sslmode", [""])[0] not in {"require", "verify-ca", "verify-full"}:
        raise ValueError("TLS is required")
    return value.strip()


def clean_environment(url):
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(
        DATABASE_URL=validate_url(url),
        APP_ENV="staging",
        TESTING="0",
        HTTPS_REDIRECT="0",
        CORS_ORIGINS="http://127.0.0.1:8001",
        RUN_MIGRATIONS_ON_STARTUP="0",
        PUSH_OUTBOX_ENABLED="0",
        PUSH_DELIVERY_ENABLED="0",
        REFERRALS_ENABLED="0",
        FIRESTORE_COMMERCE_ENABLED="0",
        FIREBASE_AUTH_ENABLED="0",
        LLM_ENABLED="0",
        ADMIN_BOOTSTRAP_ENABLED="0",
        PYTHONUNBUFFERED="1",
    )
    env["SECRET_KEY"] = secrets.token_urlsafe(48)
    return env


def preflight(url, *, expected_revision=REVISION, allow_descendants=False):
    if expected_revision not in (
        ACCOUNT_DELETION_REVISION,
        WEBHOOK_INBOX_REVISION,
        B2C_GST_REVISION,
        REVISION,
        SAVINGS_REVISION,
        CUSTOM_DESIGNS_REVISION,
        FINANCIAL_REVISION,
        CATALOGUE_REVISION,
        INBOX_REVISION,
        BALANCE_REVISION,
        DELIVERY_DRAFT_REVISION,
        REFERRAL_REVISION,
        REVIEW_PURCHASE_REVISION,
        REVIEW_PHOTOS_REVISION,
        BILLING_RECEIPTS_REVISION,
        BILLING_DOCUMENTS_REVISION,
        ORDER_CANCELLATIONS_REVISION,
        PURCHASE_IDENTITY_REVISION,
        CUSTOMER_PROFILE_REVISION,
    ):
        raise ValueError("Unsupported staging schema requirement")
    import psycopg

    with psycopg.connect(validate_url(url), connect_timeout=10) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        db, user = conn.execute("SELECT current_database(), current_user").fetchone()
        if (db, user) != (DATABASE, ROLE):
            raise ValueError("Unexpected database identity")
        tables = {
            row[0]
            for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        }
        if not tables:
            return "empty"
        if "alembic_version" not in tables:
            raise ValueError("Existing database needs manual schema review")
        versions = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        supported = [
            REVISION,
            SAVINGS_REVISION,
            CUSTOM_DESIGNS_REVISION,
            FINANCIAL_REVISION,
            CATALOGUE_REVISION,
            INBOX_REVISION,
            BALANCE_REVISION,
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
            B2C_GST_REVISION,
            WEBHOOK_INBOX_REVISION,
            ACCOUNT_DELETION_REVISION,
        ]
        if versions != [(expected_revision,)]:
            if (
                not allow_descendants
                or len(versions) != 1
                or versions[0][0] not in supported
                or supported.index(versions[0][0]) < supported.index(expected_revision)
            ):
                raise ValueError(
                    "Unexpected schema revision; no automatic stamp or migration allowed"
                )
            expected_revision = versions[0][0]
        if expected_revision == ACCOUNT_DELETION_REVISION:
            if "account_erasure_receipts" not in tables:
                raise ValueError("Required account erasure receipt schema is missing")
            columns = set(
                conn.execute(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name IN "
                    "('users', 'complaint_tickets', 'account_erasure_receipts')"
                ).fetchall()
            )
            required = {
                ("users", "deletion_frozen_at"),
                ("complaint_tickets", "deletion_requested_at"),
                ("complaint_tickets", "deletion_auth_at"),
                ("complaint_tickets", "deletion_confirmed_at"),
                ("account_erasure_receipts", "id"),
                ("account_erasure_receipts", "actor_id"),
                ("account_erasure_receipts", "deleted_counts"),
                ("account_erasure_receipts", "created_at"),
                ("account_erasure_receipts", "external_cleanup_pending"),
            }
            if not required.issubset(columns):
                raise ValueError("Required account deletion schema columns are missing")
            expected_revision = WEBHOOK_INBOX_REVISION
        if expected_revision == WEBHOOK_INBOX_REVISION:
            if not WEBHOOK_INBOX_TABLES.issubset(tables):
                raise ValueError("Required durable webhook inbox schema is missing")
            expected_revision = B2C_GST_REVISION
        if expected_revision == B2C_GST_REVISION:
            if not B2C_GST_TABLES.issubset(tables):
                raise ValueError("Required B2C approval/adjustment/supply schema is missing")
            expected_revision = CUSTOMER_PROFILE_REVISION
        if not {"push_devices", "push_events", "push_attempts"}.issubset(tables):
            raise ValueError("Required push schema tables are missing")
        if expected_revision in (
            SAVINGS_REVISION,
            CUSTOM_DESIGNS_REVISION,
            FINANCIAL_REVISION,
            CATALOGUE_REVISION,
            INBOX_REVISION,
            BALANCE_REVISION,
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not SAVINGS_TABLES.issubset(tables):
            raise ValueError("Required savings schema tables are missing")
        if expected_revision in (
            CUSTOM_DESIGNS_REVISION,
            FINANCIAL_REVISION,
            CATALOGUE_REVISION,
            INBOX_REVISION,
            BALANCE_REVISION,
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not CUSTOM_DESIGNS_TABLES.issubset(tables):
            raise ValueError("Required custom-design schema tables are missing")
        if expected_revision in (
            FINANCIAL_REVISION,
            CATALOGUE_REVISION,
            INBOX_REVISION,
            BALANCE_REVISION,
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not FINANCIAL_TABLES.issubset(tables):
            raise ValueError("Required rewards/voucher schema tables are missing")
        if expected_revision in (
            CATALOGUE_REVISION,
            INBOX_REVISION,
            BALANCE_REVISION,
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not CATALOGUE_TABLES.issubset(tables):
            raise ValueError("Required catalogue schema tables are missing")
        if (
            expected_revision
            in (
                INBOX_REVISION,
                BALANCE_REVISION,
                DELIVERY_DRAFT_REVISION,
                REFERRAL_REVISION,
                REVIEW_PURCHASE_REVISION,
                REVIEW_PHOTOS_REVISION,
                BILLING_RECEIPTS_REVISION,
                BILLING_DOCUMENTS_REVISION,
                ORDER_CANCELLATIONS_REVISION,
                PURCHASE_IDENTITY_REVISION,
                CUSTOMER_PROFILE_REVISION,
            )
            and "inbox_broadcasts" not in tables
        ):
            raise ValueError("Required inbox audit schema is missing")
        if expected_revision in (
            BALANCE_REVISION,
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not {
            "custom_design_balance_requests",
            "custom_design_balance_checkouts",
            "custom_design_balance_entries",
        }.issubset(tables):
            raise ValueError("Required balance schema tables are missing")
        if expected_revision in (
            DELIVERY_DRAFT_REVISION,
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not {
            "delivery_drafts",
            "delivery_draft_audits",
        }.issubset(tables):
            raise ValueError("Required inactive delivery draft schema tables are missing")
        if expected_revision in (
            REFERRAL_REVISION,
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not REFERRAL_TABLES.issubset(tables):
            raise ValueError("Required referral schema tables are missing")
        if expected_revision in (
            REVIEW_PURCHASE_REVISION,
            REVIEW_PHOTOS_REVISION,
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ):
            columns = conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'product_reviews'"
            ).fetchall()
            if ("verified_order_id",) not in columns:
                raise ValueError("Required review purchase attribution column is missing")
        if (
            expected_revision
            in (
                REVIEW_PHOTOS_REVISION,
                BILLING_RECEIPTS_REVISION,
                BILLING_DOCUMENTS_REVISION,
                ORDER_CANCELLATIONS_REVISION,
                PURCHASE_IDENTITY_REVISION,
                CUSTOMER_PROFILE_REVISION,
            )
            and "review_photos" not in tables
        ):
            raise ValueError("Required private review photo schema is missing")
        if expected_revision in (
            BILLING_RECEIPTS_REVISION,
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not BILLING_RECEIPT_TABLES.issubset(tables):
            raise ValueError("Required immutable savings receipt schema is missing")
        if expected_revision in (
            BILLING_DOCUMENTS_REVISION,
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not BILLING_DOCUMENT_TABLES.issubset(tables):
            raise ValueError("Required immutable billing document schema is missing")
        if expected_revision in (
            ORDER_CANCELLATIONS_REVISION,
            PURCHASE_IDENTITY_REVISION,
            CUSTOMER_PROFILE_REVISION,
        ) and not {
            "order_cancellations",
            "order_cancellation_events",
        }.issubset(tables):
            raise ValueError("Required cancellation audit schema is missing")
        if expected_revision in (PURCHASE_IDENTITY_REVISION, CUSTOMER_PROFILE_REVISION) and not {
            "purchase_identities",
            "purchase_identity_reviews",
            "purchase_identity_uses",
        }.issubset(tables):
            raise ValueError("Required encrypted buyer identity schema is missing")
        if expected_revision == CUSTOMER_PROFILE_REVISION and not {
            "customer_profiles",
            "customer_contact_challenges",
        }.issubset(tables):
            raise ValueError("Required customer contact verification schema is missing")
        return "ready"


def migrate_child():
    validate_url(os.environ.get("DATABASE_URL", ""))
    sys.path.insert(0, str(REPO))
    from alembic.config import Config

    from alembic import command

    config = Config(str(REPO / "alembic.ini"))
    config.set_main_option("script_location", str(REPO / "alembic"))
    config.set_main_option("prepend_sys_path", str(REPO))
    command.upgrade(config, "head")


def payment_test_environment(key_id, key_secret):
    if not key_id.startswith("rzp_test_") or not key_id[len("rzp_test_") :].isalnum():
        raise ValueError("Only a Razorpay test key ID is accepted")
    if not key_secret or any(c.isspace() or not c.isprintable() for c in key_secret):
        raise ValueError("A nonempty Razorpay test key secret is required")
    return {"RAZORPAY_KEY_ID": key_id, "RAZORPAY_KEY_SECRET": key_secret}


def staging_auth_environment():
    # Public project identifier only; users and permissions remain in staging SQL.
    return {"FIREBASE_PROJECT_ID": "sona-jewellery-app", "FIREBASE_AUTH_ENABLED": "1"}


def sms_staging_environment(username, password, pepper):
    if not username or not password or any(not c.isprintable() for c in username + password):
        raise ValueError("SMS credentials must be nonempty single-line values")
    if username == password:
        raise ValueError("Replace the exposed SMS password before using staging")
    if len(pepper) < 32 or any(c.isspace() or not c.isprintable() for c in pepper):
        raise ValueError("Use a reusable random staging phone secret of at least 32 characters")
    return {
        "SMS_OTP_ENABLED": "1",
        "SMS_PROVIDER": "onhand",
        "ONHANDSMS_API_URL": "https://api.onhandsms.com/api/v2/sendsms",
        "ONHANDSMS_USERNAME": username,
        "ONHANDSMS_PASSWORD": password,
        "ONHANDSMS_SENDER_ID": "SONAJS",
        "ONHANDSMS_TEMPLATE_ID": "1707173372695978586",
        "ONHANDSMS_METHOD": "POST",
        "ONHANDSMS_PAYLOAD_FORMAT": "form",
        "ONHANDSMS_PAYLOAD_TEMPLATE": json.dumps(
            {
                "username": "{username}",
                "password": "{password}",
                "senderid": "{sender_id}",
                "number": "{phone_local}",
                "istamil": "0",
                "dlttemplateid": "{template_id}",
                "message": "{message}",
            }
        ),
        "ONHANDSMS_MESSAGE_TEMPLATE": (
            "Dear User,\nYour mobile verification code is {otp}\n"
            "Please don't share this.\nThanks,\nSONA JEWELLERS"
        ),
        "PHONE_AUTH_PEPPER": pepper,
    }


def webhook_test_environment(secret):
    if len(secret) < 32 or any(c.isspace() or not c.isprintable() for c in secret):
        raise ValueError("Use a dedicated random test webhook secret of at least 32 characters")
    return {"RAZORPAY_WEBHOOK_SECRET": secret}


def ai_staging_environment(base_url, model, api_key):
    parsed = urlparse(base_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Use an HTTPS provider URL without credentials or query parameters")
    for value in (base_url, model, api_key):
        if not value or any(c.isspace() or not c.isprintable() for c in value):
            raise ValueError("Provider settings must be nonempty single-line values")
    return {
        "LLM_ENABLED": "1",
        "LLM_BASE_URL": base_url,
        "LLM_MODEL": model,
        "LLM_API_KEY": api_key,
    }


def main(test_payments=False, firebase_auth=False, onhand_sms=False, test_webhook=False, ai=False):
    if test_webhook and not test_payments:
        raise ValueError("Test webhook configuration requires --test-payments")
    if not sys.stdin.isatty():
        raise ValueError("Run in an interactive terminal for hidden input")
    print("Select Neon branch staging, database snchatbot_staging, role staging_owner.")
    print("Use its DIRECT URL with pooling OFF. Production must not be selected.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        url = validate_url(getpass.getpass("Paste staging connection URL (hidden): "))
    print("Validated staging database and role. Branch selection must be confirmed in Neon.")
    print("This will migrate an empty staging database and run a loopback-only backend.")
    print("Startup may create demo products; these are not your real inventory.")
    if input("Type START_STAGING to continue: ").strip() != "START_STAGING":
        print("Cancelled. No database changes made.")
        return
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8001))
    state = preflight(url)
    env = clean_environment(url)
    # Empty working directory prevents config.py from loading the repository .env.
    # No credentials or subprocess logs are written to disk.
    with tempfile.TemporaryDirectory(prefix="snchatbot-staging-") as working:
        if state == "empty":
            print("Migrating the dedicated staging database...")
            subprocess.run(  # nosec B603 - fixed local script, no shell
                [sys.executable, str(Path(__file__).resolve()), "--migrate-child"],
                cwd=working,
                env=env,
                check=True,
                timeout=180,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        if preflight(url) != "ready":
            raise RuntimeError("Staging schema verification failed")
        print("Staging schema verified: " + REVISION)
        if firebase_auth:
            env.update(staging_auth_environment())
            print("Firebase login enabled for sona-jewellery-app; no admin grants are added.")
        if test_payments:
            print("Enter TEST keys only. Neither value is saved or displayed.")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                key_id = getpass.getpass("Razorpay TEST Key ID (hidden): ")
                key_secret = getpass.getpass("Razorpay TEST Key Secret (hidden): ")
            env.update(payment_test_environment(key_id, key_secret))
        if test_webhook:
            print("Use a dedicated TEST webhook secret, matching the Razorpay test dashboard.")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                secret = getpass.getpass("Razorpay TEST webhook secret (hidden): ")
            env.update(webhook_test_environment(secret))
        if ai:
            print("AI requests may incur provider charges. No request is made at startup.")
            if input("Type ENABLE_AI to configure staging AI: ").strip() != "ENABLE_AI":
                print("AI setup cancelled; backend was not started.")
                return
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                base_url = getpass.getpass("AI provider HTTPS base URL (hidden): ")
                model = getpass.getpass("AI model available to your account (hidden): ")
                api_key = getpass.getpass("AI staging API key (hidden): ")
            env.update(ai_staging_environment(base_url, model, api_key))
        if onhand_sms:
            print("OnhandSMS sends REAL SMS and may use paid credits, even in staging.")
            print("Use the rotated password. Store one random 32+ character phone secret")
            print("in your password manager and reuse it on EVERY staging restart.")
            if input("Type ENABLE_SMS to enable sending from the app: ").strip() != "ENABLE_SMS":
                print("SMS setup cancelled; backend was not started.")
                return
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                username = getpass.getpass("OnhandSMS username (hidden): ")
                password = getpass.getpass("New OnhandSMS password (hidden): ")
                pepper = getpass.getpass("Reusable staging phone secret (hidden): ")
            env.update(sms_staging_environment(username, password, pepper))
        process = subprocess.Popen(  # nosec B603 - fixed local module, no shell
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--app-dir",
                str(REPO),
                "--host",
                "127.0.0.1",
                "--port",
                "8001",
                "--workers",
                "1",
                "--no-proxy-headers",
            ],
            cwd=working,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(60):
                if process.poll() is not None:
                    raise RuntimeError("Local backend exited before readiness")
                try:
                    with urlopen("http://127.0.0.1:8001/ready", timeout=2) as response:  # nosec B310 - fixed loopback URL
                        payload = json.load(response)
                        database = payload.get("dependencies", {}).get("database", {})
                        if (
                            response.status == 200
                            and payload.get("status") == "ok"
                            and database.get("status") == "ok"
                        ):
                            break
                except (OSError, ValueError):
                    pass
                time.sleep(1)
            else:
                raise RuntimeError("Local staging readiness timed out")
            if onhand_sms:
                sms = payload.get("dependencies", {}).get("sms_otp", {})
                if sms.get("status") != "configured" or sms.get("provider") != "onhand":
                    raise RuntimeError("Backend did not load OnhandSMS settings")
                print("ONHANDSMS CONFIGURED: HTTPS POST. SMS delivery not yet verified.")
            print("STAGING READY: http://127.0.0.1:8001/ready")
            if firebase_auth:
                print(
                    "Customer Firebase login configured; actual sign-in still needs verification."
                )
            print("Keep this terminal open. Ctrl+C stops only this local backend.")
            if test_payments:
                payment = payload.get("dependencies", {}).get("razorpay", {})
                if not payment.get("checkout_api_configured"):
                    raise RuntimeError("Backend did not load test payment configuration")
                print("RAZORPAY TEST KEYS LOADED. Provider authentication is not yet verified.")
                print("Webhook, login and delivery checks remain separate prerequisites.")
            else:
                print("Payment credentials have not been configured.")
            if test_webhook:
                if (
                    not payload.get("dependencies", {})
                    .get("razorpay", {})
                    .get("webhook_configured")
                ):
                    raise RuntimeError("Backend did not load the test webhook secret")
                print("TEST WEBHOOK SECRET LOADED. Provider delivery is NOT verified.")
                print(
                    "Loopback is not reachable by Razorpay; a public staging HTTPS URL is required."
                )
            if ai:
                if payload.get("dependencies", {}).get("llm", {}).get("status") != "configured":
                    raise RuntimeError("Backend did not load AI configuration")
                print("AI SETTINGS LOADED. Provider access and grounded replies are NOT verified.")
            print("No production changes.")
            process.wait()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--migrate-child"]:
            migrate_child()
        elif sys.argv[1:] and set(sys.argv[1:]) <= {
            "--test-payments",
            "--firebase-auth",
            "--onhand-sms",
            "--test-webhook",
            "--ai",
        }:
            main(
                test_payments="--test-payments" in sys.argv,
                firebase_auth="--firebase-auth" in sys.argv,
                onhand_sms="--onhand-sms" in sys.argv,
                test_webhook="--test-webhook" in sys.argv,
                ai="--ai" in sys.argv,
            )
        elif sys.argv[1:]:
            raise ValueError("No command-line credentials accepted")
        else:
            main()
    except KeyboardInterrupt:
        print("Local staging stopped.")
    except Exception as exc:
        print("Staging setup stopped (" + type(exc).__name__ + "). No production changes.")
        print("Do not share the URL. Report which step stopped; staging may be partially migrated.")
        sys.exit(1)
