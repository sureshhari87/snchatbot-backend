"""Production worker preparation. Default is NO access; activation is separately gated."""

import argparse
import json
import math
import os
import re
import signal
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REVISION = "0043_webhook_inbox"
TABLES = ("razorpay_inbox_events", "razorpay_inbox_jobs", "razorpay_inbox_workers")
FINANCIAL_FLAGS = (
    "REFERRALS_ENABLED",
    "SAVINGS_ENABLED",
    "CUSTOM_DESIGNS_ENABLED",
    "CUSTOM_DESIGN_BALANCE_ENABLED",
    "CUSTOM_DESIGN_BALANCE_RAZORPAY_ENABLED",
)


def target_url(source):
    from sqlalchemy.engine import make_url

    if source.get("APP_ENV") != "production" or source.get("TESTING") != "0":
        raise ValueError("Explicit production environment required")
    url = make_url(source.get("DATABASE_URL", ""))
    if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise ValueError("Persistent synchronous PostgreSQL required")
    if not all((url.host, url.database, url.username, url.password)) or url.port not in {
        None,
        5432,
    }:
        raise ValueError("Explicit PostgreSQL identity required")
    if (
        url.host in {"localhost", "127.0.0.1", "::1", source.get("STAGING_NEON_HOST")}
        or "-pooler" in url.host
    ):
        raise ValueError("Use the reviewed direct production database endpoint")
    if url.database == "snchatbot_staging" or url.username == "staging_owner":
        raise ValueError("Production cannot use the staging identity")
    for name, actual in (("HOST", url.host), ("NAME", url.database), ("USER", url.username)):
        if source.get("RAZORPAY_WEBHOOK_DB_" + name) != actual:
            raise ValueError("Database target does not match the explicit production pins")
    if set(url.query) - {"sslmode", "sslrootcert", "channel_binding"}:
        raise ValueError("Connection overrides are not allowed")
    if url.query.get("sslmode") != "verify-full" or url.query.get("sslrootcert") != "system":
        raise ValueError("Certificate and hostname verification using system CA roots required")
    if "channel_binding" in url.query and url.query["channel_binding"] != "require":
        raise ValueError("Do not weaken configured channel binding")
    if not re.fullmatch(r"rzp_live_[A-Za-z0-9]{1,100}", source.get("RAZORPAY_KEY_ID", "")):
        raise ValueError("Explicit LIVE provider key mode required")
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def environment(source, *, read_only):
    url = target_url(source)
    env = {key: value for key, value in source.items() if not key.upper().startswith("PG")}
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "OPENSSL_CONF", "OPENSSL_MODULES"):
        env.pop(name, None)
    for flag in (
        "APP_DEBUG",
        "RUN_MIGRATIONS_ON_STARTUP",
        "RUN_MIGRATIONS_BEFORE_START",
        "ADMIN_BOOTSTRAP_ENABLED",
        "RECOVERY_EXPORT_ENABLED",
        "PUSH_OUTBOX_ENABLED",
        "PUSH_DELIVERY_ENABLED",
        "FIRESTORE_COMMERCE_ENABLED",
    ):
        if source.get(flag, "0") != "0":
            raise ValueError("Keep unrelated integrations, migration and recovery writes disabled")
        env[flag] = "0"
    if source.get("APP_MODULE", "main:app") != "main:app":
        raise ValueError("Use the normal application module, not a recovery entry")
    env.update(
        DATABASE_URL=url,
        PYTHON_DOTENV_DISABLED="1",
        PGCONNECT_TIMEOUT="10",
        PGOPTIONS="-c search_path=pg_catalog,public -c lock_timeout=5000 "
        "-c statement_timeout=30000 -c default_transaction_read_only="
        + ("on" if read_only else "off"),
    )
    return env


def processing_configuration(source):
    from cryptography.fernet import Fernet

    key = source.get("RAZORPAY_KEY_SECRET", "")
    if not key or any(character.isspace() or not character.isprintable() for character in key):
        raise ValueError("Provider authentication settings are missing or malformed")
    if source.get("REWARDS_VOUCHERS_ENABLED") != "1":
        raise ValueError("Use the reviewed SQL financial checkout")
    if any(source.get(flag) not in {"0", "1"} for flag in FINANCIAL_FLAGS):
        raise ValueError("Explicit financial flags matching the web release required")
    if source["CUSTOM_DESIGN_BALANCE_ENABLED"] == "1" and source["CUSTOM_DESIGNS_ENABLED"] != "1":
        raise ValueError("Custom balance requires custom designs")
    if (
        source["CUSTOM_DESIGN_BALANCE_RAZORPAY_ENABLED"] == "1"
        and source["CUSTOM_DESIGN_BALANCE_ENABLED"] != "1"
    ):
        raise ValueError("Online custom balance requires the balance feature")
    Fernet(source.get("VOUCHER_CODE_ENCRYPTION_KEY", "").encode("ascii"))


def preflight(url, source, *, monitor_role):
    import psycopg

    if psycopg.pq.version() < 160000:
        raise ValueError("A libpq version supporting system CA roots is required")
    with psycopg.connect(
        url,
        connect_timeout=10,
        options="-c search_path=pg_catalog,public "
        "-c default_transaction_read_only=on -c statement_timeout=15000 -c lock_timeout=5000",
    ) as conn:
        if conn.execute("SELECT current_database(), current_user").fetchone() != (
            source["RAZORPAY_WEBHOOK_DB_NAME"],
            source["RAZORPAY_WEBHOOK_DB_USER"],
        ):
            raise ValueError("Connected database identity differs from the reviewed target")
        if conn.execute("SHOW transaction_read_only").fetchone() != ("on",):
            raise ValueError("Preflight must be read-only")
        if conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
        ).fetchone() != (False, False):
            raise ValueError("Do not use superuser or RLS-bypassing database credentials")
        if conn.execute("SELECT version_num FROM public.alembic_version").fetchall() != [
            (REVISION,)
        ]:
            raise ValueError("Schema revision requires a separate review")
        for table in TABLES:
            if conn.execute("SELECT to_regclass(%s)", ("public." + table,)).fetchone() == (None,):
                raise ValueError("Required inbox table is missing")
            if conn.execute(
                "SELECT has_table_privilege(current_user, %s, 'SELECT')", ("public." + table,)
            ).fetchone() != (True,):
                raise ValueError("The service needs read access to inbox tables")
            if monitor_role and conn.execute(
                "SELECT has_table_privilege(current_user, %s, 'INSERT,UPDATE,DELETE,TRUNCATE')",
                ("public." + table,),
            ).fetchone() != (False,):
                raise ValueError("Use a read-only role for production monitoring")
        if not monitor_role:
            for table, privileges in (
                ("razorpay_inbox_jobs", ("UPDATE",)),
                ("razorpay_inbox_workers", ("INSERT", "UPDATE", "DELETE")),
            ):
                for privilege in privileges:
                    if conn.execute(
                        "SELECT has_table_privilege(current_user, %s, %s)",
                        ("public." + table, privilege),
                    ).fetchone() != (True,):
                        raise ValueError("Required worker queue permissions are missing")
        conn.rollback()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true", help="Approved read-only target/schema/monitor-role check"
    )
    action.add_argument(
        "--serve", action="store_true", help="Separately approved continuous production worker"
    )
    action.add_argument(
        "--monitor", action="store_true", help="Separately approved read-only production monitor"
    )
    parser.add_argument("--interval", type=float)
    parser.add_argument("--backlog-seconds", type=int, default=300)
    parser.add_argument("--alert-repeat-seconds", type=int, default=900)
    parser.add_argument("--check-role", choices=("worker", "monitor"), default="worker")
    args = parser.parse_args(argv)
    if not (args.check or args.serve or args.monitor):
        print("Production service disabled. No database, provider or monitoring access.")
        return 0
    backend, previous, engine = None, {}, None
    try:
        if os.getenv("RAZORPAY_WEBHOOK_PRODUCTION_APPROVED", "0") != "1":
            raise ValueError("Local preparation does not authorize a production connection")
        if Path(".env").exists() or (REPO / ".env").exists():
            raise ValueError("Use private service configuration, not repository dotenv")
        interval = args.interval if args.interval is not None else (2 if args.serve else 30)
        if not math.isfinite(interval) or not 1 <= interval <= 60:
            raise ValueError("Invalid poll interval")
        if not 30 <= args.backlog_seconds <= 86400 or not 60 <= args.alert_repeat_seconds <= 86400:
            raise ValueError("Invalid alert threshold")
        if not args.check:
            flags = ["RAZORPAY_WEBHOOK_INBOX_ENABLED"]
            flags += (
                ["RAZORPAY_WEBHOOK_WORKER_ENABLED", "RAZORPAY_WEBHOOK_SERVICE_ENABLED"]
                if args.serve
                else ["RAZORPAY_WEBHOOK_MONITOR_ENABLED"]
            )
            if any(os.getenv(flag, "0") != "1" for flag in flags):
                raise ValueError("Separate explicit production activation flags required")
        sys.path.insert(0, str(REPO))
        env = environment(os.environ, read_only=not args.serve)
        os.environ.clear()
        os.environ.update(env)
        if args.serve:
            processing_configuration(env)
        preflight(
            env["DATABASE_URL"],
            env,
            monitor_role=args.monitor or (args.check and args.check_role == "monitor"),
        )
        if args.check:
            print(
                json.dumps(
                    {
                        "result": "PRODUCTION_SERVICE_PREFLIGHT_OK",
                        "read_only": True,
                        "worker_started": False,
                        "provider_access": False,
                    }
                )
            )
            return 0
        from sqlalchemy import text

        import main as backend
        from database import SessionLocal, engine
        from webhook_inbox import settings_from_env
        from webhook_inbox_supervision import (
            StopFlag,
            run_production_monitor,
            run_production_worker,
        )

        settings = settings_from_env()
        if args.serve and interval > settings.heartbeat_seconds / 2:
            raise ValueError("Poll interval exceeds the heartbeat budget")
        if args.monitor and not (backend.sentry_is_configured() or backend.MONITORING_WEBHOOK_URL):
            raise ValueError("An approved alert destination is required")
        with SessionLocal() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            if backend.database_dependency_status(db).get("status") != "ok":
                raise ValueError("Production application schema is not ready")
            db.rollback()
        stop = StopFlag()
        for name in (signal.SIGINT, signal.SIGTERM):
            previous[name] = signal.signal(name, stop.request)
        if args.serve:
            run_production_worker(
                SessionLocal, settings, backend.apply_razorpay_webhook, stop, interval=interval
            )
        else:
            run_production_monitor(
                SessionLocal,
                settings,
                backend.send_monitoring_alert,
                stop,
                interval=interval,
                backlog_seconds=args.backlog_seconds,
                repeat_seconds=args.alert_repeat_seconds,
            )
        return 0
    except Exception:
        print("Production service stopped. Details withheld. No automatic deployment or migration.")
        if backend is not None and args.serve:
            try:
                backend.send_monitoring_alert("payments.razorpay_inbox_worker_failed")
            except Exception:
                print("Worker failure alert could not be accepted.")
        return 1
    finally:
        for name, handler in previous.items():
            signal.signal(name, handler)
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
