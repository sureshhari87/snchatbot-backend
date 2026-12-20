"""Synthetic launcher settings stay random and compatible with the unchanged scanner."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from scripts import secret_hygiene_check as hygiene
from scripts import test_webhook_inbox_isolated as launcher


def test_launcher_source_passes_secret_hygiene():
    assert hygiene.scan_file(Path(launcher.__file__)) == []


def test_generated_test_keys_are_fresh_and_parent_credentials_are_not_inherited(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        launcher.sys,
        "argv",
        ["test_webhook_inbox_isolated.py", "tests/test_webhook_worker_entry.py"],
    )
    monkeypatch.setattr(
        launcher.tempfile,
        "mkdtemp",
        Mock(side_effect=[str(tmp_path / "first"), str(tmp_path / "second")]),
    )
    child = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(launcher.subprocess, "run", child)
    monkeypatch.setenv("DATABASE_URL", "postgresql://synthetic.invalid/never-connect")
    monkeypatch.setenv("SECRET_KEY", "synthetic-parent-value")
    monkeypatch.setenv("PHONE_AUTH_PEPPER", "synthetic-parent-pepper")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-parent-value")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "synthetic-parent-value")
    monkeypatch.setenv("PGPASSWORD", "synthetic-parent-value")
    monkeypatch.setenv("SENTRY_DSN", "synthetic-parent-value")

    assert launcher.main() == 0
    assert launcher.main() == 0

    first, second = [call.kwargs["env"] for call in child.call_args_list]
    for env in (first, second):
        assert env["APP_ENV"] == "test" and env["TESTING"] == "1"
        assert env["DATABASE_URL"] == "sqlite://"
        assert env["SECRET_KEY"].startswith("test-")
        assert len(env["SECRET_KEY"].removeprefix("test-")) >= 43
        assert len(env["PHONE_AUTH_PEPPER"]) >= 43
        assert env["SECRET_KEY"] != "synthetic-parent-value"
        assert env["PHONE_AUTH_PEPPER"] != "synthetic-parent-pepper"
        assert env["RAZORPAY_WEBHOOK_INBOX_ENABLED"] == "0"
        assert env["RAZORPAY_WEBHOOK_WORKER_ENABLED"] == "0"
        assert env["RUN_MIGRATIONS_ON_STARTUP"] == "0"
        assert env["PYTHON_DOTENV_DISABLED"] == "1"
        assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
        for key in ("OPENAI_API_KEY", "RAZORPAY_KEY_SECRET", "PGPASSWORD", "SENTRY_DSN"):
            assert key not in env
    assert first["SECRET_KEY"] != second["SECRET_KEY"]
    assert first["PHONE_AUTH_PEPPER"] != second["PHONE_AUTH_PEPPER"]


def test_scanner_still_rejects_secret_assignments(monkeypatch, tmp_path):
    monkeypatch.setattr(hygiene, "ROOT", tmp_path)
    sample = tmp_path / "fixture.txt"
    key = "PAYMENT_SECRET"
    sample.write_text(key + ' = "' + "deliberate-fixture-value" + '"\n', encoding="utf-8")
    assert hygiene.scan_file(sample) == ["fixture.txt:1: secret-like assignment"]


def test_scanner_still_rejects_provider_token_shapes(monkeypatch, tmp_path):
    monkeypatch.setattr(hygiene, "ROOT", tmp_path)
    sample = tmp_path / "fixture.txt"
    sample.write_text("sk-" + "A" * 32, encoding="utf-8")
    assert hygiene.scan_file(sample) == ["fixture.txt:1: token-like secret"]
