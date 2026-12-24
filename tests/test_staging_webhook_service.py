"""Offline staging-only CLI guards; no service activation or provider calls."""

import argparse
import json
import signal
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import staging_webhook_service as entry
from tests.test_webhook_inbox import SETTINGS

HOST = "ep-synthetic.c-3.ap-southeast-1.aws.neon.tech"
URL = f"postgresql://staging_owner:synthetic@{HOST}/snchatbot_staging?sslmode=require"


def configure(monkeypatch):
    values = dict(
        APP_ENV="staging",
        TESTING="0",
        DATABASE_URL=URL,
        STAGING_NEON_HOST=HOST,
        APP_DEBUG="0",
        RAZORPAY_KEY_ID="rzp_test_synthetic",
        REFERRALS_ENABLED="0",
        RAZORPAY_WEBHOOK_INBOX_ENABLED="1",
        RAZORPAY_WEBHOOK_WORKER_ENABLED="1",
        RAZORPAY_WEBHOOK_SERVICE_ENABLED="1",
        RAZORPAY_WEBHOOK_MONITOR_ENABLED="1",
    )
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return values


def test_default_does_not_validate_connect_or_import_runtime(monkeypatch):
    guard = Mock(side_effect=AssertionError("No service operation allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main([]) == 0
    guard.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["--serve"],
        ["--serve", "--max-cycles", "1"],
        ["--monitor"],
        ["--monitor", "--max-cycles", "0"],
        ["--serve", "--max-cycles", "1", "--inbox-id", "pay_synthetic"],
    ],
)
def test_unbounded_or_unselected_staging_runs_are_rejected(monkeypatch, args):
    configure(monkeypatch)
    guard = Mock(side_effect=AssertionError("No target access allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main(args) == 1
    guard.assert_not_called()


@pytest.mark.parametrize("action", ["--serve", "--monitor", "--check"])
def test_production_is_rejected_before_database_or_processing_setup(monkeypatch, action):
    configure(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    connect, processing = Mock(), Mock()
    monkeypatch.setattr("scripts.webhook_inbox_worker.check_staging", connect)
    monkeypatch.setattr("scripts.webhook_inbox_worker.check_processing_configuration", processing)
    assert entry.main([action, "--max-cycles", "1", "--inbox-id", "a" * 32]) == 1
    connect.assert_not_called()
    processing.assert_not_called()


@pytest.mark.parametrize(
    "flag",
    [
        "RAZORPAY_WEBHOOK_SERVICE_ENABLED",
        "RAZORPAY_WEBHOOK_WORKER_ENABLED",
        "RAZORPAY_WEBHOOK_INBOX_ENABLED",
    ],
)
def test_each_worker_activation_flag_is_required(monkeypatch, flag):
    configure(monkeypatch)
    monkeypatch.setenv(flag, "0")
    guard = Mock(side_effect=AssertionError("No target access allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main(["--serve", "--max-cycles", "1", "--inbox-id", "a" * 32]) == 1
    guard.assert_not_called()


def test_environment_is_pinned_cleans_libpq_and_rejects_unrelated_writes():
    source = dict(
        APP_ENV="staging",
        TESTING="0",
        DATABASE_URL=URL,
        STAGING_NEON_HOST=HOST,
        PGHOSTADDR="203.0.113.5",
        PGSERVICE="unapproved",
        PGOPTIONS="unapproved",
    )
    env = entry.environment(source, read_only=True)
    assert env["DATABASE_URL"] == URL
    assert "PGHOSTADDR" not in env and "PGSERVICE" not in env
    assert "default_transaction_read_only=on" in env["PGOPTIONS"]
    assert (
        "default_transaction_read_only=off"
        in entry.environment(source, read_only=False)["PGOPTIONS"]
    )
    for flag in (
        "RUN_MIGRATIONS_ON_STARTUP",
        "RUN_MIGRATIONS_BEFORE_START",
        "APP_DEBUG",
        "ADMIN_BOOTSTRAP_ENABLED",
        "RECOVERY_EXPORT_ENABLED",
        "PUSH_DELIVERY_ENABLED",
        "PUSH_OUTBOX_ENABLED",
        "FIRESTORE_COMMERCE_ENABLED",
    ):
        with pytest.raises(ValueError):
            entry.environment({**source, flag: "1"}, read_only=False)
    for changes in (
        {"APP_ENV": "production"},
        {"TESTING": "1"},
        {"STAGING_NEON_HOST": "wrong.neon.tech"},
    ):
        with pytest.raises(ValueError):
            entry.environment({**source, **changes}, read_only=True)


def test_check_is_readonly_without_processing_or_heartbeat(monkeypatch, capsys):
    configure(monkeypatch)
    for flag in ("RAZORPAY_WEBHOOK_INBOX_ENABLED", "RAZORPAY_WEBHOOK_WORKER_ENABLED"):
        monkeypatch.setenv(flag, "0")
    preflight, processing = Mock(), Mock()
    monkeypatch.setattr("scripts.webhook_inbox_worker.check_staging", preflight)
    monkeypatch.setattr("scripts.webhook_inbox_worker.check_processing_configuration", processing)
    assert entry.main(["--check"]) == 0
    assert json.loads(capsys.readouterr().out)["worker_started"] is False
    preflight.assert_called_once_with(URL)
    processing.assert_not_called()


@pytest.fixture
def runtime(monkeypatch):
    configure(monkeypatch)
    preflight, processing = Mock(), Mock()
    monkeypatch.setattr("scripts.webhook_inbox_worker.check_staging", preflight)
    monkeypatch.setattr("scripts.webhook_inbox_worker.check_processing_configuration", processing)
    settings = replace(SETTINGS, scope="staging:test")
    monkeypatch.setattr("webhook_inbox.settings_from_env", Mock(return_value=settings))
    db, factory, engine = Mock(), Mock(), Mock()

    class Context:
        def __enter__(self):
            return db

        def __exit__(self, *args):
            return False

    factory.return_value = Context()
    backend = SimpleNamespace(
        database_dependency_status=Mock(return_value={"status": "ok"}),
        send_monitoring_alert=Mock(),
        apply_razorpay_webhook=Mock(),
        sentry_is_configured=Mock(return_value=True),
        MONITORING_WEBHOOK_URL="",
    )
    monkeypatch.setitem(sys.modules, "main", backend)
    monkeypatch.setitem(
        sys.modules, "database", SimpleNamespace(SessionLocal=factory, engine=engine)
    )
    serve, monitor = Mock(), Mock()
    monkeypatch.setattr("webhook_inbox_supervision.run_worker", serve)
    monkeypatch.setattr("webhook_inbox_supervision.run_monitor", monitor)
    monkeypatch.setattr(
        entry, "install_signals", Mock(return_value={signal.SIGTERM: "synthetic-old"})
    )
    restore = Mock()
    monkeypatch.setattr(entry.signal, "signal", restore)
    return SimpleNamespace(
        backend=backend,
        engine=engine,
        db=db,
        factory=factory,
        settings=settings,
        serve=serve,
        monitor=monitor,
        processing=processing,
        restore=restore,
    )


def test_worker_entry_preserves_receipt_and_cycle_bounds_and_cleans_up(runtime):
    assert entry.main(["--serve", "--max-cycles", "2", "--inbox-id", "a" * 32]) == 0
    assert runtime.serve.call_args.kwargs == dict(interval=2, event_id="a" * 32, max_cycles=2)
    assert runtime.serve.call_args.args[:3] == (
        runtime.factory,
        runtime.settings,
        runtime.backend.apply_razorpay_webhook,
    )
    runtime.monitor.assert_not_called()
    runtime.engine.dispose.assert_called_once()
    runtime.restore.assert_called_once_with(signal.SIGTERM, "synthetic-old")


def test_monitor_never_loads_provider_processing_configuration(runtime, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "0")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SERVICE_ENABLED", "0")
    assert entry.main(["--monitor", "--max-cycles", "2"]) == 0
    runtime.processing.assert_not_called()
    runtime.serve.assert_not_called()
    assert runtime.monitor.call_args.args[2] is runtime.backend.send_monitoring_alert
    assert "default_transaction_read_only=on" in entry.os.environ["PGOPTIONS"]


def test_monitor_requires_a_configured_alert_destination(runtime):
    runtime.backend.sentry_is_configured.return_value = False
    assert entry.main(["--monitor", "--max-cycles", "1"]) == 1
    runtime.monitor.assert_not_called()
    runtime.serve.assert_not_called()
    runtime.backend.send_monitoring_alert.assert_not_called()
    runtime.engine.dispose.assert_called_once()


def test_worker_failure_is_nonzero_and_alert_does_not_expose_exception(runtime, capsys):
    runtime.serve.side_effect = RuntimeError("private database URL")
    assert entry.main(["--serve", "--max-cycles", "1", "--inbox-id", "a" * 32]) == 1
    runtime.backend.send_monitoring_alert.assert_called_once_with(
        "payments.razorpay_inbox_worker_failed"
    )
    assert "private database URL" not in capsys.readouterr().out
    runtime.engine.dispose.assert_called_once()


def test_signal_handler_only_sets_stop_flag(monkeypatch):
    from webhook_inbox_supervision import StopFlag

    handlers = {}
    monkeypatch.setattr(
        entry.signal, "signal", lambda name, callback: handlers.setdefault(name, callback)
    )
    stop = StopFlag()
    entry.install_signals(stop)
    handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert stop.requested


@pytest.mark.parametrize("value", ["0", "61", "nan", "inf"])
def test_invalid_poll_intervals_are_rejected(value):
    with pytest.raises(argparse.ArgumentTypeError):
        entry.seconds(value)
