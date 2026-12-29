"""Synthetic queue races in a NEW password-protected loopback-only cluster."""

import os
import secrets
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from tests.test_webhook_inbox import NOW, SETTINGS, payload, save
from tests.test_webhook_inbox_migration import migration
from webhook_inbox_models import WebhookInboxJob as Job
from webhook_inbox_worker import claim_one, process_claim, run_one


@pytest.fixture
def inbox_postgres(tmp_path_factory):
    if os.environ.get("RUN_LOCAL_POSTGRES_TESTS") != "1":
        pytest.skip("Explicit temporary-local PostgreSQL opt-in required")
    binaries = Path(os.environ["LOCAL_POSTGRES_BIN"])
    suffix = ".exe" if os.name == "nt" else ""
    assert (binaries / ("initdb" + suffix)).is_file()
    directory = tmp_path_factory.mktemp("inbox-disposable-postgres")
    data = directory / "cluster"
    password_file = directory / "synthetic-password.txt"
    password = secrets.token_urlsafe(32)
    password_file.write_text(password, encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}

    def run(tool, *args):
        with (directory / (tool + ".log")).open("ab") as log:
            subprocess.run(
                [str(binaries / (tool + suffix)), *map(str, args)],
                stdout=log,
                stderr=log,
                env=env,
                check=True,
                timeout=240,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

    engine = None
    try:
        run(
            "initdb",
            "-D",
            data,
            "-U",
            "inbox_test",
            "-A",
            "scram-sha-256",
            "--pwfile",
            password_file,
            "--no-sync",
            "--no-locale",
            "-E",
            "UTF8",
        )
        password_file.unlink()
        run(
            "pg_ctl",
            "-D",
            data,
            "-l",
            directory / "server.log",
            "-w",
            "start",
            "-o",
            f"-h 127.0.0.1 -p {port} -c unix_socket_directories=",
        )
        engine = create_engine(
            URL.create(
                "postgresql+psycopg",
                username="inbox_test",
                password=password,
                host="127.0.0.1",
                port=port,
                database="postgres",
            ),
            connect_args={"connect_timeout": 5, "options": "-c statement_timeout=8000"},
        )
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        with engine.begin() as connection:
            module = migration()
            module.op = Operations(MigrationContext.configure(connection))
            module.upgrade()
            module.downgrade()
            module.upgrade()
        with engine.begin() as db:
            db.execute(text("CREATE TABLE synthetic_settlements (id TEXT PRIMARY KEY, value INT)"))
        yield sessionmaker(bind=engine, autoflush=False)
    finally:
        if engine:
            engine.dispose()
        if (data / "postmaster.pid").exists():
            run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
        password_file.unlink(missing_ok=True)


def new_event(factory):
    key = uuid4().hex
    value = payload(payment="pay_" + key)
    return save(factory, value, key)[0], value, key


def test_concurrent_duplicate_receipts_have_exactly_one_job(inbox_postgres):
    factory = inbox_postgres
    key = uuid4().hex
    value = payload(payment="pay_" + key)
    barrier = Barrier(4)

    def receive(_):
        barrier.wait(timeout=10)
        return save(factory, value, key)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(receive, range(4)))
    assert len({r[0] for r in results}) == 1
    assert sum(not r[1] for r in results) == 1
    with factory() as db:
        assert db.query(Job).filter_by(event_id=results[0][0]).count() == 1


def test_duplicate_ack_does_not_wait_for_worker_lock(inbox_postgres):
    factory = inbox_postgres
    identity, value, key = new_event(factory)
    claim = claim_one(factory, SETTINGS, NOW)
    assert claim and claim.event_id == identity
    entered, release = Event(), Event()

    def hold(db, event):
        entered.set()
        assert release.wait(10)
        return {"status": "finalized"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(process_claim, factory, SETTINGS, claim, hold, NOW)
        try:
            assert entered.wait(10)
            start = time.monotonic()
            duplicate = pool.submit(save, factory, value, key)
            assert duplicate.result(timeout=3) == (identity, True)
            assert time.monotonic() - start < 3
            # Even an expired lease cannot be stolen while its worker holds the row lock.
            assert claim_one(factory, SETTINGS, NOW + timedelta(days=1)) is None
        finally:
            release.set()
        assert worker.result(timeout=10) == "done"


def test_two_workers_do_not_execute_one_claim_twice(inbox_postgres):
    factory = inbox_postgres
    identity, _, _ = new_event(factory)
    entered, release = Event(), Event()
    calls = []

    def handler(db, event):
        calls.append(event["id"])
        db.execute(text("INSERT INTO synthetic_settlements VALUES (:id, 1)"), {"id": identity})
        entered.set()
        assert release.wait(10)
        return {"status": "finalized"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run_one, factory, SETTINGS, handler, NOW)
        try:
            assert entered.wait(10)
            second = pool.submit(run_one, factory, SETTINGS, handler, NOW + timedelta(days=1))
            assert second.result(timeout=3) == "idle"
        finally:
            release.set()
        assert first.result(timeout=10) == "done"
    assert len(calls) == 1
    with factory() as db:
        assert (
            db.execute(
                text("SELECT COUNT(*) FROM synthetic_settlements WHERE id=:id"), {"id": identity}
            ).scalar()
            == 1
        )


def test_selected_receipt_does_not_fall_back_when_locked_or_done(inbox_postgres):
    factory = inbox_postgres
    other, _, _ = new_event(factory)
    selected, value, _ = new_event(factory)
    calls = []

    def handler(db, event):
        calls.append(event)
        return {"status": "idempotent"}

    with factory() as locked:
        locked.scalar(select(Job).where(Job.event_id == selected).with_for_update())
        assert run_one(factory, SETTINGS, handler, NOW, event_id=selected) == "idle"
    assert run_one(factory, SETTINGS, handler, NOW, event_id=selected) == "done"
    assert run_one(factory, SETTINGS, handler, NOW, event_id=selected) == "idle"
    assert len(calls) == 1
    assert (
        calls[0]["payload"]["payment"]["entity"]["id"]
        == value["payload"]["payment"]["entity"]["id"]
    )
    with factory() as db:
        assert db.get(Job, selected).attempts == 1
        assert db.get(Job, other).state == "pending"
        assert db.get(Job, other).attempts == 0


def test_postgres_crash_recovery_keeps_settlement_once(inbox_postgres):
    factory = inbox_postgres
    identity, _, _ = new_event(factory)

    class Crash(BaseException):
        pass

    def settle(db, event):
        db.execute(
            text("INSERT INTO synthetic_settlements VALUES (:id, 1) ON CONFLICT DO NOTHING"),
            {"id": identity},
        )
        return {"status": "finalized"}

    def crash():
        raise Crash()

    claim = claim_one(factory, SETTINGS, NOW)
    with pytest.raises(Crash):
        process_claim(factory, SETTINGS, claim, settle, NOW, after_business_commit=crash)
    assert run_one(factory, SETTINGS, settle, NOW + timedelta(seconds=121)) == "done"
    with factory() as db:
        assert db.get(Job, identity).attempts == 2
        assert (
            db.execute(
                text("SELECT COUNT(*) FROM synthetic_settlements WHERE id=:id"), {"id": identity}
            ).scalar()
            == 1
        )


def test_postgres_receipts_and_nonempty_migration_are_preserved(inbox_postgres):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    factory = inbox_postgres
    identity, _, _ = new_event(factory)
    for statement in (
        "UPDATE razorpay_inbox_events SET event_name='changed'",
        "DELETE FROM razorpay_inbox_events",
    ):
        with factory() as db, pytest.raises(DBAPIError):
            db.execute(text(statement))
    with factory() as db:
        module = migration()
        module.op = Operations(MigrationContext.configure(db.connection()))
        with pytest.raises(RuntimeError, match="Refusing"):
            module.downgrade()
        assert db.get(Job, identity).state == "pending"
