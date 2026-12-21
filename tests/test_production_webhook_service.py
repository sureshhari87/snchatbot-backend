"""Production entry-point preparation tested offline with synthetic configuration."""

import json
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url

from scripts import production_webhook_service as entry
from tests.test_webhook_inbox import SETTINGS

HOST = "ep-synthetic-production.neon.tech"
DATABASE = "synthetic_production"
ROLE = "synthetic_worker"
URL = f"postgresql://{ROLE}:synthetic@{HOST}/{DATABASE}?sslmode=verify-full&sslrootcert=system&channel_binding=require"


def source():
    return dict(
        APP_ENV="production",
        TESTING="0",
        DATABASE_URL=URL,
        RAZORPAY_WEBHOOK_DB_HOST=HOST,
        RAZORPAY_WEBHOOK_DB_NAME=DATABASE,
        RAZORPAY_WEBHOOK_DB_USER=ROLE,
        RAZORPAY_KEY_ID="rzp_live_synthetic",
    )


def configure(monkeypatch):
    values = {
        **source(),
        "RAZORPAY_WEBHOOK_PRODUCTION_APPROVED": "1",
        "RAZORPAY_WEBHOOK_INBOX_ENABLED": "1",
        "RAZORPAY_WEBHOOK_WORKER_ENABLED": "1",
        "RAZORPAY_WEBHOOK_SERVICE_ENABLED": "1",
        "RAZORPAY_WEBHOOK_MONITOR_ENABLED": "1",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_default_does_not_load_configuration_or_access_services(monkeypatch):
    guard = Mock(side_effect=AssertionError("No operation allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main([]) == 0
    guard.assert_not_called()


@pytest.mark.parametrize("action", ["--check", "--serve", "--monitor"])
def test_preparation_does_not_approve_production_access(monkeypatch, action):
    configure(monkeypatch)
    monkeypatch.delenv("RAZORPAY_WEBHOOK_PRODUCTION_APPROVED")
    guard = Mock(side_effect=AssertionError("No target access allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main([action]) == 1
    guard.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"APP_ENV": "staging"},
        {"TESTING": "1"},
        {"RAZORPAY_KEY_ID": "rzp_test_synthetic"},
        {"RAZORPAY_WEBHOOK_DB_HOST": "wrong.neon.tech"},
        {"RAZORPAY_WEBHOOK_DB_NAME": "wrong"},
        {"RAZORPAY_WEBHOOK_DB_USER": "wrong"},
        {"STAGING_NEON_HOST": HOST},
        {"DATABASE_URL": "sqlite://"},
        {"DATABASE_URL": URL.replace("verify-full", "require")},
        {"DATABASE_URL": URL.replace("sslrootcert=system", "sslrootcert=unreviewed")},
        {"DATABASE_URL": URL + "&hostaddr=203.0.113.5"},
        {"DATABASE_URL": URL + "&options=unreviewed"},
        {"DATABASE_URL": URL.replace("channel_binding=require", "channel_binding=disable")},
    ],
)
def test_wrong_identity_mode_or_tls_is_rejected_before_connection(monkeypatch, change):
    connect = Mock(side_effect=AssertionError("No connection allowed"))
    monkeypatch.setattr("psycopg.connect", connect)
    with pytest.raises(ValueError):
        entry.target_url({**source(), **change})
    connect.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        URL.replace(HOST, "localhost"),
        URL.replace(HOST, "ep-synthetic-pooler.neon.tech"),
        URL.replace(DATABASE, "snchatbot_staging"),
        URL.replace(ROLE, "staging_owner"),
    ],
)
def test_even_matching_pins_cannot_approve_staging_or_local_targets(url):
    parsed = make_url(url)
    values = {
        **source(),
        "DATABASE_URL": url,
        "RAZORPAY_WEBHOOK_DB_HOST": parsed.host,
        "RAZORPAY_WEBHOOK_DB_NAME": parsed.database,
        "RAZORPAY_WEBHOOK_DB_USER": parsed.username,
    }
    with pytest.raises(ValueError):
        entry.target_url(values)


def test_valid_target_driver_normalization_and_environment_cleanup():
    assert entry.target_url(source()) == make_url(URL).render_as_string(hide_password=False)
    assert entry.target_url(
        {**source(), "DATABASE_URL": URL.replace("postgresql://", "postgresql+psycopg://")}
    ) == entry.target_url(source())
    values = {
        **source(),
        "PGHOSTADDR": "203.0.113.5",
        "PGSERVICE": "unapproved",
        "PGPASSWORD": "test-sentinel",
        "SSL_CERT_FILE": "unapproved-ca-file",
        "OPENSSL_CONF": "unapproved-tls-config",
    }
    env = entry.environment(values, read_only=True)
    assert "PGHOSTADDR" not in env and "PGSERVICE" not in env and "PGPASSWORD" not in env
    assert "SSL_CERT_FILE" not in env and "OPENSSL_CONF" not in env
    assert "default_transaction_read_only=on" in env["PGOPTIONS"]
    assert "search_path=pg_catalog,public" in env["PGOPTIONS"]
    assert (
        "default_transaction_read_only=off"
        in entry.environment(values, read_only=False)["PGOPTIONS"]
    )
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
        with pytest.raises(ValueError):
            entry.environment({**values, flag: "1"}, read_only=False)
    with pytest.raises(ValueError):
        entry.environment({**values, "APP_MODULE": "unreviewed:app"}, read_only=False)


def test_processing_requires_explicit_matching_financial_profile():
    values = {flag: "0" for flag in entry.FINANCIAL_FLAGS}
    values.update(
        RAZORPAY_KEY_SECRET="test-provider-value",
        REWARDS_VOUCHERS_ENABLED="1",
        VOUCHER_CODE_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    )
    entry.processing_configuration(values)
    for change in (
        {"RAZORPAY_KEY_SECRET": ""},
        {"REWARDS_VOUCHERS_ENABLED": "0"},
        {"VOUCHER_CODE_ENCRYPTION_KEY": "invalid"},
        {"REFERRALS_ENABLED": ""},
        {"CUSTOM_DESIGN_BALANCE_ENABLED": "1"},
        {"CUSTOM_DESIGN_BALANCE_RAZORPAY_ENABLED": "1"},
    ):
        with pytest.raises(ValueError):
            entry.processing_configuration({**values, **change})


class Connection:
    def __init__(self, fault=None):
        self.fault, self.statements, self.rolled_back = fault, [], False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.statements.append(sql)
        assert sql.startswith(("SELECT", "SHOW"))
        if "current_database()" in sql:
            rows = [(DATABASE, "wrong" if self.fault == "identity" else ROLE)]
        elif sql.startswith("SHOW"):
            rows = [("off" if self.fault == "writable" else "on",)]
        elif "rolsuper" in sql:
            rows = [(self.fault == "superuser", self.fault == "bypass")]
        elif "alembic_version" in sql:
            rows = [("unexpected" if self.fault == "revision" else entry.REVISION,)]
        elif "to_regclass" in sql:
            rows = [(None if self.fault == "missing_table" else "present",)]
        elif "INSERT,UPDATE,DELETE,TRUNCATE" in sql:
            rows = [(self.fault == "monitor_writer",)]
        else:
            rows = [
                (
                    self.fault != "permission"
                    and not (self.fault == "worker_write" and len(params or ()) == 2),
                )
            ]
        return SimpleNamespace(fetchone=lambda: rows[0], fetchall=lambda: rows)

    def rollback(self):
        self.rolled_back = True


@pytest.mark.parametrize("monitor_role", [False, True])
def test_preflight_only_reads_identity_schema_and_permissions(monkeypatch, monitor_role):
    connection = Connection()
    connect = Mock(return_value=connection)
    monkeypatch.setattr("psycopg.connect", connect)
    monkeypatch.setattr("psycopg.pq.version", lambda: 180000)
    entry.preflight(URL, source(), monitor_role=monitor_role)
    assert connection.rolled_back
    assert "default_transaction_read_only=on" in connect.call_args.kwargs["options"]
    assert all(sql.startswith(("SELECT", "SHOW")) for sql in connection.statements)


@pytest.mark.parametrize(
    "fault",
    [
        "identity",
        "writable",
        "superuser",
        "bypass",
        "revision",
        "missing_table",
        "permission",
        "monitor_writer",
    ],
)
def test_preflight_rejects_unapproved_schema_or_role(monkeypatch, fault):
    monkeypatch.setattr("psycopg.connect", Mock(return_value=Connection(fault)))
    monkeypatch.setattr("psycopg.pq.version", lambda: 180000)
    with pytest.raises(ValueError):
        entry.preflight(URL, source(), monitor_role=True)


def test_unsupported_tls_client_stops_before_connection(monkeypatch):
    connect = Mock()
    monkeypatch.setattr("psycopg.connect", connect)
    monkeypatch.setattr("psycopg.pq.version", lambda: 150000)
    with pytest.raises(ValueError):
        entry.preflight(URL, source(), monitor_role=False)
    connect.assert_not_called()


def test_worker_missing_mutation_grants_is_rejected_readonly(monkeypatch):
    monkeypatch.setattr("psycopg.connect", Mock(return_value=Connection("worker_write")))
    monkeypatch.setattr("psycopg.pq.version", lambda: 180000)
    with pytest.raises(ValueError):
        entry.preflight(URL, source(), monitor_role=False)


@pytest.fixture
def runtime(monkeypatch):
    configure(monkeypatch)
    preflight, processing = Mock(), Mock()
    monkeypatch.setattr(entry, "preflight", preflight)
    monkeypatch.setattr(entry, "processing_configuration", processing)
    settings = replace(SETTINGS, scope="production:live")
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
        apply_razorpay_webhook=Mock(),
        send_monitoring_alert=Mock(),
        sentry_is_configured=Mock(return_value=True),
        MONITORING_WEBHOOK_URL="",
    )
    monkeypatch.setitem(sys.modules, "main", backend)
    monkeypatch.setitem(
        sys.modules, "database", SimpleNamespace(SessionLocal=factory, engine=engine)
    )
    worker, monitor = Mock(), Mock()
    monkeypatch.setattr("webhook_inbox_supervision.run_production_worker", worker)
    monkeypatch.setattr("webhook_inbox_supervision.run_production_monitor", monitor)
    signals = Mock(return_value="synthetic-old-handler")
    monkeypatch.setattr(entry.signal, "signal", signals)
    return SimpleNamespace(
        preflight=preflight,
        processing=processing,
        settings=settings,
        db=db,
        factory=factory,
        engine=engine,
        backend=backend,
        worker=worker,
        monitor=monitor,
        signals=signals,
    )


def test_check_never_loads_processing_or_runtime(runtime, capsys):
    assert entry.main(["--check"]) == 0
    assert json.loads(capsys.readouterr().out)["provider_access"] is False
    runtime.preflight.assert_called_once_with(
        entry.target_url(source()), entry.os.environ, monitor_role=False
    )
    runtime.processing.assert_not_called()
    runtime.factory.assert_not_called()
    runtime.worker.assert_not_called()
    runtime.monitor.assert_not_called()


def test_worker_delegates_continuous_operation_and_restores_signals(runtime):
    assert entry.main(["--serve"]) == 0
    runtime.preflight.assert_called_once()
    assert runtime.preflight.call_args.kwargs == {"monitor_role": False}
    assert runtime.worker.call_args.args[:3] == (
        runtime.factory,
        runtime.settings,
        runtime.backend.apply_razorpay_webhook,
    )
    assert runtime.worker.call_args.kwargs == {"interval": 2}
    runtime.monitor.assert_not_called()
    assert runtime.signals.call_count == 4
    runtime.engine.dispose.assert_called_once()


def test_explicit_monitor_role_check_remains_readonly(runtime):
    assert entry.main(["--check", "--check-role", "monitor"]) == 0
    assert runtime.preflight.call_args.kwargs == {"monitor_role": True}
    runtime.processing.assert_not_called()
    runtime.factory.assert_not_called()


def test_monitor_has_no_payment_secret_requirement_and_no_writes(runtime, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "0")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SERVICE_ENABLED", "0")
    assert entry.main(["--monitor"]) == 0
    runtime.processing.assert_not_called()
    runtime.worker.assert_not_called()
    assert runtime.preflight.call_args.kwargs == {"monitor_role": True}
    assert "default_transaction_read_only=on" in entry.os.environ["PGOPTIONS"]
    assert runtime.monitor.call_args.args[2] is runtime.backend.send_monitoring_alert


def test_monitor_requires_alert_destination(runtime):
    runtime.backend.sentry_is_configured.return_value = False
    assert entry.main(["--monitor"]) == 1
    runtime.monitor.assert_not_called()
    runtime.backend.send_monitoring_alert.assert_not_called()


def test_fatal_worker_error_is_nonzero_sanitized_and_closes_engine(runtime, capsys):
    runtime.worker.side_effect = RuntimeError("private database credentials")
    assert entry.main(["--serve"]) == 1
    assert "private database credentials" not in capsys.readouterr().out
    runtime.backend.send_monitoring_alert.assert_called_once_with(
        "payments.razorpay_inbox_worker_failed"
    )
    runtime.engine.dispose.assert_called_once()


@pytest.mark.parametrize(
    "flag",
    [
        "RAZORPAY_WEBHOOK_INBOX_ENABLED",
        "RAZORPAY_WEBHOOK_WORKER_ENABLED",
        "RAZORPAY_WEBHOOK_SERVICE_ENABLED",
    ],
)
def test_worker_activation_flags_are_independent_gates(monkeypatch, flag):
    configure(monkeypatch)
    monkeypatch.setenv(flag, "0")
    guard = Mock(side_effect=AssertionError("No target access allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main(["--serve"]) == 1
    guard.assert_not_called()


def test_production_entry_has_no_manual_replay_selector(monkeypatch):
    guard = Mock()
    monkeypatch.setattr(entry, "environment", guard)
    with pytest.raises(SystemExit) as error:
        entry.main(["--serve", "--inbox-id", "a" * 32])
    assert error.value.code == 2
    guard.assert_not_called()


def test_monitor_has_its_own_activation_gate(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_MONITOR_ENABLED", "0")
    guard = Mock(side_effect=AssertionError("No target access allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main(["--monitor"]) == 1
    guard.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["--interval", "nan"],
        ["--interval", "inf"],
        ["--interval", "0"],
        ["--backlog-seconds", "29"],
        ["--alert-repeat-seconds", "59"],
    ],
)
def test_invalid_intervals_stop_before_target_access(monkeypatch, args):
    configure(monkeypatch)
    guard = Mock(side_effect=AssertionError("No target access allowed"))
    monkeypatch.setattr(entry, "environment", guard)
    assert entry.main(["--monitor", *args]) == 1
    guard.assert_not_called()
