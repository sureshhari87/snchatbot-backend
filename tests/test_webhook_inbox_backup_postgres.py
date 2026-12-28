"""Restore synthetic queue data only inside a new loopback-only test cluster."""

import json
import os
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from scripts import backup_database
from tests.test_webhook_inbox import NOW, SETTINGS
from tests.test_webhook_inbox_postgres import inbox_postgres as inbox_postgres
from tests.test_webhook_inbox_postgres import new_event
from webhook_inbox_models import WebhookInboxEvent as Receipt
from webhook_inbox_models import WebhookInboxJob as Job
from webhook_inbox_models import WebhookInboxWorker as Worker
from webhook_inbox_supervision import queue_health
from webhook_inbox_worker import heartbeat, run_one


def snapshot(factory):
    with factory() as db:
        values = {}
        for model in (Receipt, Job, Worker):
            table = model.__table__
            rows = db.execute(select(table).order_by(*table.primary_key.columns))
            values[table.name] = [tuple(row) for row in rows]
        values["synthetic_settlements"] = list(
            db.execute(text("SELECT id, value FROM synthetic_settlements ORDER BY id")).tuples()
        )
        return values


def test_restore_preserves_queue_states_and_does_not_repeat_settlement(inbox_postgres, tmp_path):
    source = inbox_postgres.kw["bind"]
    url = source.url
    assert url.host == "127.0.0.1" and url.username == "inbox_test"
    assert url.database == "postgres" and url.port is not None
    identities = {}
    for attempts, state in enumerate(("pending", "retry", "processing", "done", "dead_letter")):
        identity, _, _ = new_event(inbox_postgres)
        identities[state] = identity
        with inbox_postgres() as db:
            job = db.get(Job, identity)
            job.state, job.attempts, job.updated_at = state, attempts, NOW
            job.due_at = NOW + timedelta(seconds=600) if state == "retry" else NOW
            job.lease_token = "a" * 32 if state == "processing" else None
            job.lease_until = NOW + timedelta(seconds=60) if state == "processing" else None
            job.completed_at = NOW if state == "done" else None
            job.error_category = "provider_unavailable" if state == "retry" else None
            job.outcome = "idempotent" if state == "done" else None
            db.commit()
    heartbeat(inbox_postgres, SETTINGS, "b" * 32, NOW - timedelta(seconds=600))
    with inbox_postgres() as db:
        db.execute(
            text("INSERT INTO synthetic_settlements VALUES (:id, 1)"),
            {"id": identities["pending"]},
        )
        db.commit()
    baseline = snapshot(inbox_postgres)

    tools = Path(os.environ["LOCAL_POSTGRES_BIN"])
    suffix = ".exe" if os.name == "nt" else ""
    archive, manifest = backup_database.backup_postgres(
        url.render_as_string(hide_password=False),
        tmp_path / "synthetic-backup",
        "synthetic-inbox-restore",
        str(tools / ("pg_dump" + suffix)),
    )
    assert archive.stat().st_size > 0
    manifest_text = manifest.read_text(encoding="utf-8")
    assert json.loads(manifest_text)["status"] == "success"
    assert url.password not in manifest_text
    assert snapshot(inbox_postgres) == baseline

    restored_url = url.set(database="synthetic_inbox_restore")
    assert restored_url.database != url.database
    with source.connect().execution_options(isolation_level="AUTOCOMMIT") as control:
        control.execute(text("CREATE DATABASE synthetic_inbox_restore"))

    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
    env.update(
        {
            "PGHOST": "127.0.0.1",
            "PGPORT": str(url.port),
            "PGUSER": url.username,
            "PGPASSWORD": url.password,
            "PGDATABASE": restored_url.database,
            "PGCONNECT_TIMEOUT": "5",
        }
    )
    restored_engine = None
    try:
        command = [str(tools / ("pg_restore" + suffix))]
        listing = subprocess.run(
            [*command, "--list", str(archive)],
            env=env,
            check=True,
            capture_output=True,
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        assert all(model.__tablename__.encode() in listing for model in (Receipt, Job, Worker))
        subprocess.run(
            [
                *command,
                "--exit-on-error",
                "--single-transaction",
                "--no-owner",
                "--no-privileges",
                "--dbname",
                restored_url.database,
                str(archive),
            ],
            env=env,
            check=True,
            capture_output=True,
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        restored_engine = create_engine(
            restored_url,
            connect_args={"connect_timeout": 5, "options": "-c statement_timeout=8000"},
        )
        restored = sessionmaker(bind=restored_engine, autoflush=False)
        assert snapshot(restored) == baseline
        with restored() as db:
            assert queue_health(db, SETTINGS, NOW)["worker_recent"] is False
        with restored() as db, pytest.raises(DBAPIError):
            db.execute(text("DELETE FROM razorpay_inbox_events"))
        assert snapshot(restored) == baseline

        calls = []

        def already_settled(db, event):
            calls.append(event)
            db.execute(
                text("INSERT INTO synthetic_settlements VALUES (:id, 1) ON CONFLICT DO NOTHING"),
                {"id": identities["pending"]},
            )
            return {"status": "idempotent"}

        assert (
            run_one(restored, SETTINGS, already_settled, NOW, event_id=identities["done"]) == "idle"
        )
        assert (
            run_one(restored, SETTINGS, already_settled, NOW, event_id=identities["pending"])
            == "done"
        )
        assert (
            run_one(restored, SETTINGS, already_settled, NOW, event_id=identities["pending"])
            == "idle"
        )
        assert len(calls) == 1
        after = snapshot(restored)
        for name in (Receipt.__tablename__, Worker.__tablename__, "synthetic_settlements"):
            assert after[name] == baseline[name]
        with restored() as db:
            assert db.get(Job, identities["pending"]).attempts == 1
            for attempts, state in enumerate(
                ("pending", "retry", "processing", "done", "dead_letter")
            ):
                if state != "pending":
                    job = db.get(Job, identities[state])
                    assert (job.state, job.attempts) == (state, attempts)
        assert snapshot(inbox_postgres) == baseline
    finally:
        env.clear()
        if restored_engine is not None:
            restored_engine.dispose()
