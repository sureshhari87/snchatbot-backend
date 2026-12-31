import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import backup_database


def test_dump_executable_must_exist_and_be_pg_dump(tmp_path):
    bad = tmp_path / "other.exe"
    bad.touch()
    with pytest.raises(ValueError):
        backup_database.pg_dump_executable(str(bad))
    good = tmp_path / "pg_dump.exe"
    good.touch()
    assert backup_database.pg_dump_executable(str(good)) == str(good.resolve())


def test_postgres_backup_keeps_password_out_of_arguments_and_manifest(monkeypatch, tmp_path):
    monkeypatch.setattr(
        backup_database, "pg_dump_executable", lambda _: str(tmp_path / "pg_dump.exe")
    )

    def run(command, **options):
        assert "private-password" not in " ".join(command)
        assert options["shell"] is False
        assert options["env"]["PGPASSWORD"] == "private-password"
        assert options["env"]["PGDATABASE"] == "testdb"
        Path(command[command.index("--file") + 1]).write_bytes(b"test-archive")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(backup_database.subprocess, "run", run)
    _, manifest = backup_database.backup_postgres(
        "postgresql+psycopg://user:private-password@localhost/testdb?sslmode=require",
        tmp_path,
        "test",
    )
    text = manifest.read_text()
    assert "private-password" not in text
    metadata = json.loads(text)
    assert metadata["restore_command"].startswith("NOT_PROVIDED:")
    assert metadata["restore_target_policy"] == "new-empty-isolated-database"
    assert "pg_restore" not in metadata["restore_command"]
    assert "--clean" not in text and "--dbname" not in text


def test_failed_dump_creates_no_success_manifest_or_raw_error(monkeypatch, tmp_path):
    monkeypatch.setattr(backup_database, "pg_dump_executable", lambda _: "synthetic-pg-dump")

    def run(command, **options):
        Path(command[command.index("--file") + 1]).write_bytes(b"partial-synthetic-archive")
        return SimpleNamespace(returncode=1, stderr=b"private-password internal-server-detail")

    monkeypatch.setattr(backup_database.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="database details withheld") as error:
        backup_database.backup_postgres(
            "postgresql://user:private-password@localhost/testdb", tmp_path, "failed"
        )
    assert "private-password" not in str(error.value)
    assert "internal-server-detail" not in str(error.value)
    assert not list(tmp_path.glob("*.manifest.json"))


def test_dump_does_not_inherit_unreviewed_postgres_target_options(monkeypatch, tmp_path):
    monkeypatch.setenv("PGSERVICE", "synthetic-unapproved-service")
    monkeypatch.setenv("PGDATABASE", "synthetic-other-database")
    monkeypatch.setenv("PGOPTIONS", "synthetic-other-options")
    monkeypatch.setattr(backup_database, "pg_dump_executable", lambda _: "synthetic-pg-dump")

    def run(command, **options):
        env = options["env"]
        assert "PGSERVICE" not in env and "PGOPTIONS" not in env
        assert env["PGHOST"] == "localhost" and env["PGDATABASE"] == "testdb"
        assert env["PGCONNECT_TIMEOUT"] == "20"
        Path(command[command.index("--file") + 1]).write_bytes(b"synthetic-archive")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(backup_database.subprocess, "run", run)
    backup_database.backup_postgres("postgresql://user:password@localhost/testdb", tmp_path, "test")
