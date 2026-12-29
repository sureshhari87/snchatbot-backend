"""Static guardrails for private files in local Docker build contexts."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def rules():
    return [
        line.strip()
        for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


@pytest.mark.parametrize(
    "pattern",
    [
        "**/backups",
        "**/exports",
        "**/recovery",
        "**/.recovery",
        "**/.pytest-tmp",
        "**/.env",
        "**/.env.*",
        "**/*.pem",
        "**/*.key",
        "**/*.p12",
        "**/*.pfx",
        "**/.aws",
        "**/.azure",
        "**/.config/gcloud",
        "**/*service-account*.json",
        "**/*service_account*.json",
        "**/*firebase-adminsdk*.json",
        "**/application_default_credentials.json",
        "**/credentials.json",
    ],
)
def test_private_material_has_recursive_build_exclusion(rules, pattern):
    assert pattern in rules


def test_only_public_environment_examples_can_be_reincluded(rules):
    allowed = {
        "!.env.example",
        "!.env.*.example",
        "!**/.env.example",
        "!**/.env.*.example",
    }
    assert {rule for rule in rules if rule.startswith("!")} <= allowed
    for exclusion, exception in (
        ("**/.env", "!**/.env.example"),
        ("**/.env.*", "!**/.env.*.example"),
    ):
        assert rules.index(exclusion) < rules.index(exception)


def test_local_verification_and_git_history_stay_out_of_image(rules):
    assert ".verify_tools" in rules
    assert ".git" in rules
    assert ".venv" in rules


def test_container_does_not_enable_migrations_or_payment_workers_by_default():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER app" in dockerfile
    assert 'CMD ["scripts/start.sh"]' in dockerfile
    for setting in (
        "RUN_MIGRATIONS_ON_STARTUP=1",
        "RUN_MIGRATIONS_BEFORE_START=1",
        "RAZORPAY_WEBHOOK_INBOX_ENABLED=1",
        "RAZORPAY_WEBHOOK_WORKER_ENABLED=1",
    ):
        assert setting not in dockerfile
