"""Default-off STAGING ONLY supervision test. Production is not supported."""

import argparse
import json
import math
import os
import re
import signal
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or not 1 <= number <= 60:
        raise argparse.ArgumentTypeError("Use a poll interval from 1 to 60 seconds")
    return number


def environment(source, *, read_only):
    from scripts.webhook_inbox_worker import staging_target

    if source.get("APP_ENV") != "staging" or source.get("TESTING") != "0":
        raise ValueError("This preparation is staging-only")
    url = staging_target(source)
    env = {key: value for key, value in source.items() if not key.upper().startswith("PG")}
    for flag in (
        "RUN_MIGRATIONS_ON_STARTUP",
        "RUN_MIGRATIONS_BEFORE_START",
        "ADMIN_BOOTSTRAP_ENABLED",
        "RECOVERY_EXPORT_ENABLED",
        "PUSH_OUTBOX_ENABLED",
        "PUSH_DELIVERY_ENABLED",
        "FIRESTORE_COMMERCE_ENABLED",
    ):
        if source.get(flag, "0") != "0":
            raise ValueError("Keep unrelated writes, migrations and recovery disabled")
        env[flag] = "0"
    if source.get("APP_DEBUG", "0") != "0":
        raise ValueError("Debug must remain disabled")
    env.update(
        DATABASE_URL=url,
        APP_DEBUG="0",
        PYTHON_DOTENV_DISABLED="1",
        PGCONNECT_TIMEOUT="10",
        PGOPTIONS="-c search_path=public -c lock_timeout=5000 "
        "-c statement_timeout=30000 -c default_transaction_read_only="
        + ("on" if read_only else "off"),
    )
    return env


def install_signals(stop):
    previous = {}
    for name in (signal.SIGINT, signal.SIGTERM):
        previous[name] = signal.signal(name, stop.request)
    return previous


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true", help="Read-only staging target/schema check"
    )
    action.add_argument(
        "--serve", action="store_true", help="Bounded worker for one staging receipt"
    )
    action.add_argument(
        "--monitor", action="store_true", help="Bounded read-only staging queue monitor"
    )
    parser.add_argument("--inbox-id")
    parser.add_argument("--max-cycles", type=int)
    parser.add_argument("--interval", type=seconds)
    parser.add_argument("--backlog-seconds", type=int, default=300)
    parser.add_argument("--alert-repeat-seconds", type=int, default=900)
    args = parser.parse_args(argv)
    if not (args.check or args.serve or args.monitor):
        print("Staging service disabled. No database, alert or provider access.")
        return 0
    backend, previous, engine = None, {}, None
    try:
        if Path(".env").exists() or (REPO / ".env").exists():
            raise ValueError("Use explicit staging service settings, not dotenv")
        if args.inbox_id is not None and not re.fullmatch(r"[0-9a-f]{32}", args.inbox_id):
            raise ValueError("Use an internal staging receipt ID")
        if not args.check:
            if (
                not 30 <= args.backlog_seconds <= 86400
                or not 60 <= args.alert_repeat_seconds <= 86400
            ):
                raise ValueError("Invalid staging alert thresholds")
            if args.max_cycles is None or not 1 <= args.max_cycles <= 300:
                raise ValueError("A bounded staging cycle count is required")
            if args.serve and args.inbox_id is None:
                raise ValueError("Select only one approved staging receipt")
            required = ["RAZORPAY_WEBHOOK_INBOX_ENABLED"]
            required += (
                ["RAZORPAY_WEBHOOK_WORKER_ENABLED", "RAZORPAY_WEBHOOK_SERVICE_ENABLED"]
                if args.serve
                else ["RAZORPAY_WEBHOOK_MONITOR_ENABLED"]
            )
            if any(os.getenv(flag, "0") != "1" for flag in required):
                raise ValueError("Explicit staging service activation required")
        sys.path.insert(0, str(REPO))
        env = environment(os.environ, read_only=not args.serve)
        from scripts.webhook_inbox_worker import check_processing_configuration, check_staging

        if args.serve:
            check_processing_configuration(env)
            if env.get("REFERRALS_ENABLED") not in {"0", "1"}:
                raise ValueError("Match the web service's explicit referral configuration")
        os.environ.clear()
        os.environ.update(env)
        check_staging(env["DATABASE_URL"])
        if args.check:
            print(
                json.dumps(
                    {
                        "result": "STAGING_SERVICE_PREFLIGHT_OK",
                        "read_only": True,
                        "worker_started": False,
                        "provider_access": False,
                    }
                )
            )
            return 0
        from webhook_inbox import settings_from_env
        from webhook_inbox_supervision import StopFlag, run_monitor, run_worker

        settings = settings_from_env()
        interval = args.interval or (2 if args.serve else 30)
        if args.serve and interval > settings.heartbeat_seconds / 2:
            raise ValueError("Poll interval exceeds the worker heartbeat budget")
        from sqlalchemy import text

        import main as backend
        from database import SessionLocal, engine

        if args.monitor and not (backend.sentry_is_configured() or backend.MONITORING_WEBHOOK_URL):
            raise ValueError("Configure and verify an approved staging alert destination")
        with SessionLocal() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            if backend.database_dependency_status(db).get("status") != "ok":
                raise ValueError("Staging application schema is not ready")
            db.rollback()
        stop = StopFlag()
        previous = install_signals(stop)
        if args.serve:
            run_worker(
                SessionLocal,
                settings,
                backend.apply_razorpay_webhook,
                stop,
                interval=interval,
                event_id=args.inbox_id,
                max_cycles=args.max_cycles,
            )
        else:
            run_monitor(
                SessionLocal,
                settings,
                backend.send_monitoring_alert,
                stop,
                interval=interval,
                max_cycles=args.max_cycles,
                backlog_seconds=args.backlog_seconds,
                repeat_seconds=args.alert_repeat_seconds,
            )
        return 0
    except Exception:
        print("Staging service stopped. Details withheld. No automatic deploy or migration.")
        if backend is not None and args.serve:
            try:
                backend.send_monitoring_alert("payments.razorpay_inbox_worker_failed")
            except Exception:
                print("Staging worker alert could not be accepted.")
        return 1
    finally:
        for name, handler in previous.items():
            signal.signal(name, handler)
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
