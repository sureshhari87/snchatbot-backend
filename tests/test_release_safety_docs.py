"""Release examples must not reintroduce unsafe restore or provisioning defaults."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = ("database-backup-plan.md", "release-runbook.md")


def document(name):
    return (ROOT / "docs" / name).read_text(encoding="utf-8")


def command_examples(name):
    return "\n".join(re.findall(r"```[^\n]*\n(.*?)```", document(name), flags=re.DOTALL))


@pytest.mark.parametrize("name", DOCUMENTS)
def test_examples_do_not_put_database_credentials_in_commands(name):
    assert not re.search(
        r"postgres(?:ql)?(?:\+psycopg2?)?://[^/\s]+:[^@/\s]+@", command_examples(name)
    )


@pytest.mark.parametrize("name", DOCUMENTS)
def test_examples_do_not_suggest_destructive_restore(name):
    assert not re.search(
        r"\bpg_restore\b[^\n]*(?:--clean\b|--create\b|(?<!\S)-c\b|(?<!\S)-C\b)",
        command_examples(name),
    )


@pytest.mark.parametrize("name", DOCUMENTS)
def test_examples_do_not_apply_a_moving_migration_revision(name):
    assert not re.search(
        r"^\s*(?:python\s+-m\s+)?alembic\s+(?:upgrade|downgrade)\s+(?:head|base)\b(?![^\n]*--sql)",
        command_examples(name),
        flags=re.MULTILINE,
    )


def test_backup_guidance_requires_private_verified_isolated_recovery():
    text = " ".join(document("database-backup-plan.md").lower().split())
    for required in (
        "explicit approval",
        "new empty isolated",
        "restore-verified",
        "provider calls disabled",
        "financial",
        "queue",
        "does not verify an environment allowlist",
    ):
        assert required in text


def test_release_admin_gate_preserves_existing_identity_and_disabled_bootstrap():
    text = document("release-runbook.md")
    section = text.split("## 1a. Admin Account And RBAC Gate", 1)[1].split("## 2.", 1)[0]
    assert "existing authorized backend admin" in section
    assert "Do not create another account" in section
    assert "ADMIN_BOOTSTRAP_ENABLED=0" in section
    assert "ADMIN_BOOTSTRAP_ENABLED=1" not in section
    assert "create_admin_user.py" not in section
