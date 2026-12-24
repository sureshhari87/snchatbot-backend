"""Explicitly activated checkout webhook worker. No work occurs by default."""

import argparse
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse


def receipt_id(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise argparse.ArgumentTypeError("Use the internal 32-character inbox receipt ID")
    return value


def staging_target(source):
    """Validate before importing runtime configuration or opening a connection."""
    from scripts.local_staging import validate_url

    if source.get("APP_ENV") != "staging" or source.get("TESTING", "0") not in {"0", "false"}:
        raise ValueError("This worker entry point is staging-only")
    value = (
        source.get("DATABASE_URL", "").strip().replace("postgresql+psycopg://", "postgresql://", 1)
    )
    value = validate_url(value)
    expected = source.get("STAGING_NEON_HOST", "").strip()
    if not expected or urlparse(value).hostname != expected:
        raise ValueError("Worker target does not match the reviewed staging host")
    return value


def check_staging(url):
    from scripts.local_staging import ACCOUNT_DELETION_REVISION, preflight

    if preflight(url, expected_revision=ACCOUNT_DELETION_REVISION) != "ready":
        raise ValueError("Staging webhook schema is not ready")


def check_processing_configuration(source):
    from cryptography.fernet import Fernet

    from scripts.local_staging import payment_test_environment

    payment_test_environment(
        source.get("RAZORPAY_KEY_ID", ""), source.get("RAZORPAY_KEY_SECRET", "")
    )
    if source.get("REWARDS_VOUCHERS_ENABLED") != "1":
        raise ValueError("The reviewed financial checkout configuration is required")
    Fernet(source.get("VOUCHER_CODE_ENCRYPTION_KEY", "").encode("ascii"))
    if any(
        source.get(name, "0") != "0" for name in ("PUSH_OUTBOX_ENABLED", "PUSH_DELIVERY_ENABLED")
    ):
        raise ValueError("Keep push sending disabled during staging worker tests")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--run", action="store_true", help="Explicitly permit processing queued events"
    )
    action.add_argument(
        "--check",
        action="store_true",
        help="Read-only staging identity/schema check; no worker or payment-provider access",
    )
    parser.add_argument("--once", action="store_true", help="Process at most one event and exit")
    parser.add_argument(
        "--inbox-id", type=receipt_id, help="Internal receipt ID approved for this staging test"
    )
    args = parser.parse_args(argv)
    if not args.run and not args.check:
        print("Worker not started. No database or provider access performed.")
        return 0
    repo = Path(__file__).resolve().parents[1]
    if Path(".env").exists() or (repo / ".env").exists():
        print("Worker stopped: use explicit service environment, not a working-directory .env.")
        return 2
    if args.run and (
        os.getenv("RAZORPAY_WEBHOOK_INBOX_ENABLED") != "1"
        or os.getenv("RAZORPAY_WEBHOOK_WORKER_ENABLED") != "1"
    ):
        print("Worker stopped: both explicit enable settings are required.")
        return 2
    if args.run and (not args.once or not args.inbox_id):
        print("Staging processing requires --once and one explicit --inbox-id. No worker started.")
        return 2
    try:
        sys.path.insert(0, str(repo))
        url = staging_target(os.environ)
        if args.run:
            check_processing_configuration(os.environ)
        # A production shell's libpq defaults must not override this explicit target.
        for name in list(os.environ):
            if name.upper().startswith("PG"):
                del os.environ[name]
        os.environ["DATABASE_URL"] = url
        os.environ["PGOPTIONS"] = (
            "-c search_path=public -c lock_timeout=5000 -c statement_timeout=30000"
        )
        os.environ["PGCONNECT_TIMEOUT"] = "10"
        check_staging(url)
        if args.check:
            from scripts.local_staging import ACCOUNT_DELETION_REVISION

            print(
                json.dumps(
                    {
                        "result": "STAGING_WORKER_PREFLIGHT_OK",
                        "revision": ACCOUNT_DELETION_REVISION,
                        "read_only": True,
                        "worker_started": False,
                        "payment_provider_access": False,
                    }
                )
            )
            return 0
        from webhook_inbox import settings_from_env

        settings = settings_from_env()
        from config import DATABASE_URL

        if not DATABASE_URL.startswith("postgresql"):
            raise ValueError("Persistent PostgreSQL is required")
        import main as backend
        from database import SessionLocal
        from webhook_inbox_worker import heartbeat, run_one

        worker_id = uuid.uuid4().hex
        while True:
            heartbeat(SessionLocal, settings, worker_id)
            result = run_one(
                SessionLocal, settings, backend.apply_razorpay_webhook, event_id=args.inbox_id
            )
            print(
                json.dumps(
                    {"event": "webhook_worker.cycle", "status": result, "inbox_id": args.inbox_id}
                ),
                flush=True,
            )
            if args.once:
                return 0
            if result == "idle":
                time.sleep(2)
    except KeyboardInterrupt:
        return 0
    except Exception:
        print(
            "Worker stopped safely. Check sanitized worker logs; no automatic deployment performed."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
