"""Offline worker entry guards; no real database, provider, or activation."""

import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet

from scripts import webhook_inbox_worker as entry

HOST = "ep-synthetic.c-3.ap-southeast-1.aws.neon.tech"
URL = f"postgresql://staging_owner:synthetic@{HOST}/snchatbot_staging?sslmode=require"


def environment():
    return {"APP_ENV": "staging", "TESTING": "0", "DATABASE_URL": URL, "STAGING_NEON_HOST": HOST}


@pytest.mark.parametrize(
    "change",
    [
        {"APP_ENV": "production"},
        {"TESTING": "1"},
        {"STAGING_NEON_HOST": ""},
        {"STAGING_NEON_HOST": "another.neon.tech"},
        {"DATABASE_URL": URL.replace("snchatbot_staging", "neondb")},
        {"DATABASE_URL": URL.replace("staging_owner", "neondb_owner")},
        {"DATABASE_URL": URL.replace("sslmode=require", "sslmode=disable")},
    ],
)
def test_wrong_target_rejected_before_connection(change, monkeypatch):
    connect = Mock(side_effect=AssertionError("No connection allowed"))
    monkeypatch.setattr("psycopg.connect", connect)
    with pytest.raises(ValueError):
        entry.staging_target({**environment(), **change})
    connect.assert_not_called()


def test_exact_target_and_driver_normalization():
    assert entry.staging_target(environment()) == URL
    assert (
        entry.staging_target(
            {**environment(), "DATABASE_URL": URL.replace("postgresql://", "postgresql+psycopg://")}
        )
        == URL
    )


def test_schema_guard_uses_exact_0046_read_only_preflight(monkeypatch):
    check = Mock(return_value="ready")
    monkeypatch.setattr("scripts.local_staging.preflight", check)
    entry.check_staging(URL)
    check.assert_called_once_with(URL, expected_revision="0046_deletion_receipt")
    check.return_value = "empty"
    with pytest.raises(ValueError):
        entry.check_staging(URL)


def test_check_mode_does_not_start_worker_or_load_provider(monkeypatch, capsys):
    for name, value in environment().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.5")
    monkeypatch.setenv("PGOPTIONS", "-c statement_timeout=1234")
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "1")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "0")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "0")
    monkeypatch.setattr(entry, "check_staging", Mock())
    provider = Mock(side_effect=AssertionError("Check mode loaded processing configuration"))
    monkeypatch.setattr(entry, "check_processing_configuration", provider)
    monkeypatch.setattr(
        "webhook_inbox_worker.heartbeat", Mock(side_effect=AssertionError("Heartbeat write"))
    )
    monkeypatch.setattr(
        "webhook_inbox_worker.run_one", Mock(side_effect=AssertionError("Job processing"))
    )
    assert entry.main(["--check"]) == 0
    assert "STAGING_WORKER_PREFLIGHT_OK" in capsys.readouterr().out
    assert "PGHOSTADDR" not in os.environ
    assert os.environ["RAZORPAY_WEBHOOK_INBOX_ENABLED"] == "0"
    assert os.environ["RAZORPAY_WEBHOOK_WORKER_ENABLED"] == "0"
    provider.assert_not_called()


def test_run_rejects_production_before_database_or_provider_setup(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "1")
    schema = Mock(side_effect=AssertionError("Production database check"))
    provider = Mock(side_effect=AssertionError("Provider configuration"))
    monkeypatch.setattr(entry, "check_staging", schema)
    monkeypatch.setattr(entry, "check_processing_configuration", provider)
    assert entry.main(["--run", "--once", "--inbox-id", "a" * 32]) == 1
    schema.assert_not_called()
    provider.assert_not_called()


@pytest.mark.parametrize(
    "arguments", [["--run"], ["--run", "--once"], ["--run", "--inbox-id", "a" * 32]]
)
def test_processing_requires_exactly_one_explicit_receipt(monkeypatch, arguments):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "1")
    guard = Mock(side_effect=AssertionError("Configuration must not load"))
    monkeypatch.setattr(entry, "staging_target", guard)
    assert entry.main(arguments) == 2
    guard.assert_not_called()


@pytest.mark.parametrize("value", ["pay_synthetic", "evt_synthetic", "", "../unsafe", "A" * 32])
def test_receipt_argument_rejects_provider_ids_and_unsafe_values(value):
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        entry.receipt_id(value)


def test_one_shot_entry_forwards_only_the_approved_receipt(monkeypatch):
    for name, value in environment().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "1")
    monkeypatch.setattr(entry, "check_staging", Mock())
    monkeypatch.setattr(entry, "check_processing_configuration", Mock())
    settings, factory, handler = object(), Mock(), Mock()
    beat, cycle = Mock(), Mock(return_value="idle")
    monkeypatch.setattr("webhook_inbox.settings_from_env", Mock(return_value=settings))
    monkeypatch.setattr("webhook_inbox_worker.heartbeat", beat)
    monkeypatch.setattr("webhook_inbox_worker.run_one", cycle)
    monkeypatch.setitem(sys.modules, "config", SimpleNamespace(DATABASE_URL=URL))
    monkeypatch.setitem(sys.modules, "database", SimpleNamespace(SessionLocal=factory))
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(apply_razorpay_webhook=handler))
    identity = "b" * 32

    assert entry.main(["--run", "--once", "--inbox-id", identity]) == 0

    cycle.assert_called_once_with(factory, settings, handler, event_id=identity)
    beat.assert_called_once()
    assert beat.call_args.args[:2] == (factory, settings)


def test_processing_rejects_live_keys_missing_financial_config_and_push():
    good = {
        "RAZORPAY_KEY_ID": "rzp_test_synthetic",
        "RAZORPAY_KEY_SECRET": "synthetic-secret",
        "REWARDS_VOUCHERS_ENABLED": "1",
        "VOUCHER_CODE_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }
    entry.check_processing_configuration(good)
    for change in (
        {"RAZORPAY_KEY_ID": "rzp_live_synthetic"},
        {"RAZORPAY_KEY_SECRET": ""},
        {"REWARDS_VOUCHERS_ENABLED": "0"},
        {"VOUCHER_CODE_ENCRYPTION_KEY": ""},
        {"PUSH_DELIVERY_ENABLED": "1"},
    ):
        with pytest.raises(ValueError):
            entry.check_processing_configuration({**good, **change})
