"""Fail-closed Render staging launcher. Never migrate or print credentials."""

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[1]
# The container must accept Render's TLS proxy connections, not just loopback.
BIND_HOST = "0.0.0.0"  # nosec B104
sys.path.insert(0, str(REPO))

from scripts.local_staging import (  # noqa: E402
    ACCOUNT_DELETION_REVISION,
    B2C_GST_REVISION,
    BILLING_DOCUMENTS_REVISION,
    CUSTOMER_PROFILE_REVISION,
    ORDER_CANCELLATIONS_REVISION,
    PURCHASE_IDENTITY_REVISION,
    REVIEW_PHOTOS_REVISION,
    payment_test_environment,
    preflight,
    sms_staging_environment,
    staging_auth_environment,
    validate_url,
    webhook_test_environment,
)

FIREBASE_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
)


def render_environment(source):
    env = dict(source)
    if env.get("APP_ENV") != "staging":
        raise ValueError("APP_ENV must be staging")
    url = validate_url(env.get("DATABASE_URL", ""))
    expected_host = env.get("STAGING_NEON_HOST", "")
    if not expected_host or urlparse(url).hostname != expected_host:
        raise ValueError("Confirm STAGING_NEON_HOST from the Neon staging branch")
    secret = env.get("SECRET_KEY", "")
    if len(secret) < 32 or any(c.isspace() or not c.isprintable() for c in secret):
        raise ValueError("Generate a dedicated staging SECRET_KEY of at least 32 characters")
    hostname = env.get("RENDER_EXTERNAL_HOSTNAME", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.onrender\.com", hostname):
        raise ValueError("Render must supply its public service hostname")
    port = int(env.get("PORT", "10000"))
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid service port")
    firebase_auth = env.get("STAGING_FIREBASE_AUTH_ENABLED", "0").strip()
    if firebase_auth not in {"0", "1"}:
        raise ValueError("STAGING_FIREBASE_AUTH_ENABLED must be 0 or 1")
    # ID-token verification uses Google's public certificates, not a service account.
    for name in (
        "FIREBASE_SERVICE_ACCOUNT_JSON",
        "FIREBASE_SERVICE_ACCOUNT_PATH",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "FIREBASE_AUTH_EMULATOR_HOST",
    ):
        env.pop(name, None)
    if firebase_auth == "1":
        auth = staging_auth_environment()
        if (
            env.get("FIREBASE_PROJECT_ID", auth["FIREBASE_PROJECT_ID"]).strip()
            != auth["FIREBASE_PROJECT_ID"]
        ):
            raise ValueError("Firebase staging auth requires the reviewed app project")
        if env.get("FIREBASE_CERTS_URL", FIREBASE_CERTS_URL) != FIREBASE_CERTS_URL:
            raise ValueError("Firebase staging auth requires Google's public certificates")
        env.update(auth)
        env["FIREBASE_REQUIRE_EMAIL_VERIFIED"] = "1"
        env["FIREBASE_CERTS_URL"] = FIREBASE_CERTS_URL
    key_id, key_secret = env.get("RAZORPAY_KEY_ID", ""), env.get("RAZORPAY_KEY_SECRET", "")
    if key_id or key_secret:
        env.update(payment_test_environment(key_id, key_secret))
    if env.get("RAZORPAY_WEBHOOK_SECRET"):
        if not key_id:
            raise ValueError("Configure test payment keys before the test webhook")
        env.update(webhook_test_environment(env["RAZORPAY_WEBHOOK_SECRET"]))
    if any(
        env.get(flag, "0").lower() in {"1", "true", "yes", "on"}
        for flag in ("SAVINGS_ENABLED", "CUSTOM_DESIGNS_ENABLED", "REWARDS_VOUCHERS_ENABLED")
    ):
        if not key_id or not key_secret or len(env.get("RAZORPAY_WEBHOOK_SECRET", "")) < 32:
            raise ValueError(
                "Financial staging requires dedicated test payment and webhook settings"
            )
        if any(
            env.get(flag, "0").lower() not in {"0", "false", "no", "off"}
            for flag in ("PUSH_OUTBOX_ENABLED", "PUSH_DELIVERY_ENABLED")
        ):
            raise ValueError("Keep push outbox and delivery disabled during financial staging")
    if env.get("SMS_OTP_ENABLED", "0").lower() in {"1", "true", "yes", "on"}:
        env.update(
            sms_staging_environment(
                env.get("ONHANDSMS_USERNAME", ""),
                env.get("ONHANDSMS_PASSWORD", ""),
                env.get("PHONE_AUTH_PEPPER", ""),
            )
        )
    financial = env.get("REWARDS_VOUCHERS_ENABLED", "0").lower()
    if financial not in {"0", "false", "no", "off", "1", "true", "yes", "on"}:
        raise ValueError("Invalid financial feature flag")
    if financial in {"1", "true", "yes", "on"}:
        from cryptography.fernet import Fernet

        try:
            Fernet(env.get("VOUCHER_CODE_ENCRYPTION_KEY", "").encode("ascii"))
        except (ValueError, UnicodeError) as error:
            raise ValueError("A dedicated voucher encryption key is required") from error
    for flag in (
        "BILLING_B2C_CONTROLS_ENABLED",
        "BILLING_IRN_REQUIRED",
        "BILLING_VERIFICATION_ENABLED",
        "PURCHASE_IDENTITY_ENABLED",
        "CUSTOMER_PROFILE_ENABLED",
        "ORDER_CANCELLATIONS_ENABLED",
        "ORDER_REFUND_EXECUTION_ENABLED",
        "BILLING_DOCUMENTS_ENABLED",
        "BILLING_SALES_ENABLED",
        "REFERRALS_ENABLED",
        "REVIEW_PHOTOS_ENABLED",
        "INBOX_BROADCAST_ENABLED",
        "DELIVERY_DRAFTS_ENABLED",
        "CUSTOM_DESIGN_BALANCE_ENABLED",
        "CUSTOM_DESIGN_BALANCE_RAZORPAY_ENABLED",
    ):
        if env.get(flag, "0").strip() not in {"0", "1"}:
            raise ValueError("New feature flags must be 0 or 1")
        env[flag] = env.get(flag, "0").strip()
    if env["ORDER_REFUND_EXECUTION_ENABLED"] == "1" and env["ORDER_CANCELLATIONS_ENABLED"] != "1":
        raise ValueError("Refund execution requires cancellation review")
    if env["PURCHASE_IDENTITY_ENABLED"] == "1":
        from cryptography.fernet import Fernet

        try:
            Fernet(env.get("PURCHASE_IDENTITY_ENCRYPTION_KEY", "").encode("ascii"))
        except (ValueError, UnicodeError):
            raise ValueError("Dedicated secure buyer identity storage is required") from None
    if any(
        env[flag] == "1"
        for flag in (
            "PURCHASE_IDENTITY_ENABLED",
            "ORDER_CANCELLATIONS_ENABLED",
            "ORDER_REFUND_EXECUTION_ENABLED",
        )
    ):
        if any(
            env.get(flag, "0") != "0" for flag in ("PUSH_OUTBOX_ENABLED", "PUSH_DELIVERY_ENABLED")
        ):
            raise ValueError("Keep push disabled during buyer identity/cancellation staging")
    if env["BILLING_SALES_ENABLED"] == "1" and env["BILLING_DOCUMENTS_ENABLED"] != "1":
        raise ValueError("Sales billing requires billing documents")
    if env["BILLING_DOCUMENTS_ENABLED"] == "1":
        from billing_profile import BillingIssuer

        try:
            BillingIssuer(**json.loads(env.get("BILLING_ISSUER_JSON", "")))
        except (ValueError, TypeError):
            raise ValueError("Reviewed billing issuer configuration is required") from None
        if any(
            env.get(flag, "0") != "0" for flag in ("PUSH_OUTBOX_ENABLED", "PUSH_DELIVERY_ENABLED")
        ):
            raise ValueError("Keep push disabled during billing staging")
    if env["REFERRALS_ENABLED"] == "1" and financial not in {"1", "true", "yes", "on"}:
        raise ValueError("Referrals require the SQL rewards/vouchers feature")
    if env["CUSTOM_DESIGN_BALANCE_ENABLED"] == "1" and env.get(
        "CUSTOM_DESIGNS_ENABLED", "0"
    ).lower() not in {"1", "true", "yes", "on"}:
        raise ValueError("Balance requires the structured custom-design feature")
    if (
        env["CUSTOM_DESIGN_BALANCE_RAZORPAY_ENABLED"] == "1"
        and env["CUSTOM_DESIGN_BALANCE_ENABLED"] != "1"
    ):
        raise ValueError("Online balance requires the balance feature")
    if env["INBOX_BROADCAST_ENABLED"] == "1" and any(
        env.get(flag, "0").lower() not in {"0", "false", "no", "off"}
        for flag in ("PUSH_OUTBOX_ENABLED", "PUSH_DELIVERY_ENABLED")
    ):
        raise ValueError("Keep push disabled during limited inbox staging")
    admin_origin = env.get("STAGING_ADMIN_ORIGIN", "").strip()
    if admin_origin not in {"", "http://localhost:7357", "http://127.0.0.1:7357"}:
        raise ValueError("STAGING_ADMIN_ORIGIN must be the exact local review console origin")
    origins = ["https://" + hostname]
    if admin_origin:
        origins.append(admin_origin)
    # Only this project's explicitly configured admin/public review channels.
    for candidate in env.get("CORS_ORIGINS", "").split(","):
        candidate = candidate.strip()
        if (
            re.fullmatch(
                r"https://sona-jewellery-app--(?:admin-review|public-pages-review)-[a-z0-9]{1,20}\.web\.app",
                candidate,
            )
            and candidate not in origins
        ):
            origins.append(candidate)
    env.update(
        DATABASE_URL=url,
        APP_DEBUG="0",
        TESTING="0",
        RUN_MIGRATIONS_ON_STARTUP="0",
        RUN_MIGRATIONS_BEFORE_START="0",
        FIRESTORE_COMMERCE_ENABLED="0",
        STAGING_FIREBASE_AUTH_ENABLED=firebase_auth,
        FIREBASE_AUTH_ENABLED=firebase_auth,
        ADMIN_BOOTSTRAP_ENABLED="0",
        OMS_ENABLED="0",
        TRUSTED_HOSTS=hostname + ",127.0.0.1,localhost",
        CORS_ORIGINS=",".join(origins),
        HTTPS_REDIRECT="1",
        PROXY_HEADERS="1",
        FORWARDED_ALLOW_IPS="*",
        RAZORPAY_TEST_NULL_DISPUTES_COMPAT="1",
        HOST=BIND_HOST,
        PORT=str(port),
        WEB_CONCURRENCY="1",
    )
    env.setdefault("SMS_OTP_ENABLED", "0")
    env.setdefault("LLM_ENABLED", "0")
    return env


def verify_database(
    url,
    *,
    billing_documents_enabled=False,
    order_cancellations_enabled=False,
    purchase_identity_enabled=False,
    customer_profile_enabled=False,
    b2c_enabled=False,
):
    revision = (
        B2C_GST_REVISION
        if b2c_enabled
        else CUSTOMER_PROFILE_REVISION
        if customer_profile_enabled
        else PURCHASE_IDENTITY_REVISION
        if purchase_identity_enabled
        else ORDER_CANCELLATIONS_REVISION
        if order_cancellations_enabled
        else BILLING_DOCUMENTS_REVISION
        if billing_documents_enabled
        else REVIEW_PHOTOS_REVISION
    )
    if preflight(url, expected_revision=revision, allow_descendants=True) != "ready":
        raise ValueError("Migrate/import the dedicated staging database locally first")
    import psycopg

    with psycopg.connect(url, connect_timeout=10) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        count = conn.execute("SELECT count(*) FROM products").fetchone()[0]
        if count == 0:
            raise ValueError("Staging catalogue is empty; refusing automatic demo seeding")


def verify_launch_schema(url):
    if preflight(url, expected_revision=ACCOUNT_DELETION_REVISION) != "ready":
        raise ValueError("Integrated launch schema is not ready")


def main():
    phase = "configuration validation"
    try:
        if (REPO / ".env").exists():
            raise ValueError("Do not deploy a repository .env file")
        env = render_environment(os.environ)
        phase = "read-only staging schema/catalogue check"
        verify_launch_schema(env["DATABASE_URL"])
        if (
            env["CUSTOMER_PROFILE_ENABLED"] == "1"
            or env["PURCHASE_IDENTITY_ENABLED"] == "1"
            or env["ORDER_CANCELLATIONS_ENABLED"] == "1"
        ):
            verify_database(
                env["DATABASE_URL"],
                billing_documents_enabled=env["BILLING_DOCUMENTS_ENABLED"] == "1",
                order_cancellations_enabled=env["ORDER_CANCELLATIONS_ENABLED"] == "1",
                purchase_identity_enabled=env["PURCHASE_IDENTITY_ENABLED"] == "1",
                customer_profile_enabled=env["CUSTOMER_PROFILE_ENABLED"] == "1",
                b2c_enabled=env.get("BILLING_B2C_CONTROLS_ENABLED", "0") == "1",
            )
        elif env["BILLING_DOCUMENTS_ENABLED"] == "1":
            verify_database(
                env["DATABASE_URL"],
                billing_documents_enabled=True,
                b2c_enabled=env.get("BILLING_B2C_CONTROLS_ENABLED", "0") == "1",
            )
        else:
            verify_database(env["DATABASE_URL"])
        os.environ.clear()
        os.environ.update(env)
        os.chdir(REPO)
        print("Render staging preflight passed. No migration ran.", flush=True)
    except Exception as error:
        print(
            "Render staging stopped during " + phase + " (" + type(error).__name__ + ").",
            flush=True,
        )
        print(
            "Check dashboard settings privately. Credentials and database errors withheld.",
            flush=True,
        )
        return 1
    # Fixed interpreter/module and validated numeric port; no shell is involved.
    os.execv(  # nosec B606
        sys.executable,
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            BIND_HOST,
            "--port",
            env["PORT"],
            "--workers",
            "1",
            "--proxy-headers",
            "--forwarded-allow-ips",
            "*",
        ],
    )


if __name__ == "__main__":
    raise SystemExit(main())
