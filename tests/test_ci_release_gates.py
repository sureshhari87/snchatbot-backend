"""Static CI contracts: security remains blocking and deployment stays main-only."""

import json
import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def workflow():
    return yaml.safe_load((ROOT / ".github" / "workflows" / "tests.yml").read_text())


def test_workflow_permissions_are_read_only():
    assert workflow()["permissions"] == {"contents": "read"}


def test_security_audit_cannot_be_ignored_or_allowed_to_fail():
    security = workflow()["jobs"]["security"]
    assert security.get("continue-on-error", False) is False
    audits = [step for step in security["steps"] if "pip-audit" in step.get("run", "")]
    assert len(audits) == 1
    audit = audits[0]
    assert audit.get("continue-on-error", False) is False
    assert "if" not in audit
    assert shlex.split(audit["run"]) == [
        "pip-audit",
        "--progress-spinner",
        "off",
        "-r",
        "requirements.txt",
    ]


def test_isolated_container_waits_for_all_required_checks():
    staging = workflow()["jobs"]["staging-smoke-tests"]
    assert {"quality", "tests", "security", "docker-build"}.issubset(staging["needs"])
    assert staging.get("continue-on-error", False) is False
    assert "if" not in staging


def test_both_supported_python_versions_remain_in_the_test_matrix():
    tests = workflow()["jobs"]["tests"]
    assert tests["strategy"]["matrix"]["python-version"] == ["3.11", "3.12"]
    assert tests["strategy"]["fail-fast"] is False
    assert tests.get("continue-on-error", False) is False


def test_container_staging_uses_only_disposable_local_database_and_no_service_secrets():
    value = workflow()
    assert value["env"]["APP_ENV"] == "test"
    assert value["env"]["DATABASE_URL"] == "sqlite://"
    staging = value["jobs"]["staging-smoke-tests"]
    assert "secrets." not in json.dumps(staging)
    postgres = staging["services"]["postgres"]["env"]
    assert postgres["POSTGRES_DB"] == "staging_ci"
    assert postgres["POSTGRES_USER"] == "staging_ci"
    start = next(
        step["run"]
        for step in staging["steps"]
        if step.get("name") == "Start isolated backend and apply migrations"
    )
    assert "@127.0.0.1:5432/staging_ci" in start
    assert "--env-file" not in start
    for setting in (
        "FIRESTORE_COMMERCE_ENABLED=0",
        "FIREBASE_AUTH_ENABLED=0",
        "LLM_ENABLED=0",
        "ADMIN_BOOTSTRAP_ENABLED=0",
        "RUN_MIGRATIONS_ON_STARTUP=0",
    ):
        assert setting in start


def test_production_deploy_remains_main_push_only_after_required_acceptance():
    production = workflow()["jobs"]["deploy-production"]
    assert production["if"] == "github.ref == 'refs/heads/main' && github.event_name == 'push'"
    assert production["environment"] == "production"
    assert {"staging-smoke-tests", "buyer-identity-postgres", "billing-postgres"}.issubset(
        production["needs"]
    )
    assert production.get("continue-on-error", False) is False


def test_container_cleanup_remains_unconditional():
    staging = workflow()["jobs"]["staging-smoke-tests"]
    cleanup = next(step for step in staging["steps"] if step.get("name") == "Stop isolated backend")
    assert cleanup["if"] == "always()"
    assert "docker rm -f staging-backend" in cleanup["run"]
