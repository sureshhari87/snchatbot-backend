"""Production-named scopes against synthetic LOCAL data only; no live credentials."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from sqlalchemy import event, text

import webhook_inbox_supervision as supervision
from tests.test_webhook_inbox import NOW, SETTINGS, payload, save
from tests.test_webhook_inbox import factory as factory
from tests.test_webhook_inbox_postgres import inbox_postgres as inbox_postgres
from webhook_inbox_models import WebhookInboxJob as Job
from webhook_inbox_models import WebhookInboxWorker as Worker
from webhook_inbox_worker import run_one

PRODUCTION = replace(SETTINGS, scope="production:live")


def test_continuous_worker_processes_its_scope_until_stop_not_just_one_receipt(
    factory, monkeypatch
):
    first = save(factory, settings=PRODUCTION)[0]
    second = save(factory, payload(payment="pay_second"), "evt_second", settings=PRODUCTION)[0]
    foreign = save(factory, payload(payment="pay_foreign"), "evt_foreign")[0]
    stop, seen = supervision.StopFlag(), []
    monkeypatch.setattr(
        supervision,
        "run_one",
        lambda f, s, h, **kwargs: run_one(f, s, h, NOW, allow_sqlite=True, **kwargs),
    )

    def settle(db, value):
        seen.append(value["id"])
        if len(seen) == 2:
            stop.request()
        db.execute(text("INSERT INTO synthetic_effects VALUES (:id, 1)"), {"id": value["id"]})
        return {"status": "finalized"}

    assert supervision.run_production_worker(factory, PRODUCTION, settle, stop, sleep=Mock()) == 2
    with factory() as db:
        assert db.get(Job, first).state == db.get(Job, second).state == "done"
        assert db.get(Job, foreign).state == "pending" and db.get(Job, foreign).attempts == 0
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 2
        assert db.query(Worker).count() == 0


def test_dead_letter_does_not_stop_the_continuous_worker(factory, monkeypatch):
    stop = supervision.StopFlag()
    outcomes = ["dead_letter", "done"]

    def cycle(*args, **kwargs):
        result = outcomes.pop(0)
        if not outcomes:
            stop.request()
        return result

    monkeypatch.setattr(supervision, "run_one", cycle)
    sleep = Mock()
    assert supervision.run_production_worker(factory, PRODUCTION, Mock(), stop, sleep=sleep) == 2
    sleep.assert_called_once_with(2)


def test_stopped_production_worker_never_opens_a_session():
    factory = Mock(side_effect=AssertionError("No database access allowed"))
    assert (
        supervision.run_production_worker(factory, PRODUCTION, Mock(), supervision.StopFlag(True))
        == 0
    )
    factory.assert_not_called()


@pytest.mark.parametrize(
    "change", [{"enabled": False}, {"scope": "staging:test"}, {"scope": "production:test"}]
)
def test_production_wrappers_reject_wrong_or_disabled_scope_before_access(change):
    factory = Mock(side_effect=AssertionError("No database access allowed"))
    settings = replace(PRODUCTION, **change)
    with pytest.raises(ValueError):
        supervision.run_production_worker(factory, settings, Mock(), supervision.StopFlag())
    with pytest.raises(ValueError):
        supervision.run_production_monitor(factory, settings, Mock(), supervision.StopFlag())
    factory.assert_not_called()


def test_worker_flag_and_heartbeat_budget_are_checked_before_access():
    for settings, interval in (
        (replace(PRODUCTION, worker_enabled=False), 2),
        (replace(PRODUCTION, heartbeat_seconds=30), 30),
    ):
        with pytest.raises(ValueError):
            supervision.run_production_worker(
                Mock(), settings, Mock(), supervision.StopFlag(), interval=interval
            )


def test_monitor_continues_until_stop_without_worker_heartbeat_or_claim(factory, monkeypatch):
    selected = save(factory, settings=PRODUCTION)[0]
    stop, sleeps, send = supervision.StopFlag(), [], Mock()
    monitor_settings = replace(PRODUCTION, worker_enabled=False)

    def pause(seconds):
        sleeps.append(seconds)
        stop.request()

    claims = Mock(side_effect=AssertionError("Monitor claimed a job"))
    monkeypatch.setattr(supervision, "run_one", claims)
    assert (
        supervision.run_production_monitor(factory, monitor_settings, send, stop, sleep=pause) == 1
    )
    assert sleeps == [30]
    with factory() as db:
        assert db.get(Job, selected).attempts == 0
        assert db.query(Worker).count() == 0
    claims.assert_not_called()


def test_database_failure_is_reported_without_credentials():
    send = Mock()
    health = supervision.production_monitor_once(
        Mock(side_effect=RuntimeError("private URL")),
        PRODUCTION,
        supervision.AlertGate(),
        send,
        now=NOW,
    )
    assert health == {}
    send.assert_called_once_with(
        supervision.PREFIX + "database_unavailable", severity="error", payload={}
    )


def test_local_postgres_continuous_worker_and_readonly_monitor(inbox_postgres):
    # This fixture creates and stops a NEW password-protected loopback-only cluster.
    factory = inbox_postgres
    selected = save(factory, settings=PRODUCTION)[0]
    stop = supervision.StopFlag()

    def settle(db, value):
        db.execute(text("INSERT INTO synthetic_settlements VALUES ('local-only', 1)"))
        stop.request()
        return {"status": "finalized"}

    assert supervision.run_production_worker(factory, PRODUCTION, settle, stop) == 1
    statements = []
    engine = factory.kw["bind"]

    def observed(conn, cursor, statement, params, context, executemany):
        statements.append(statement.strip().upper())

    event.listen(engine, "before_cursor_execute", observed)
    try:
        health = supervision.production_monitor_once(
            factory, PRODUCTION, supervision.AlertGate(), Mock(), now=NOW
        )
    finally:
        event.remove(engine, "before_cursor_execute", observed)
    assert statements[0] == "SET TRANSACTION READ ONLY"
    assert all(
        statement.startswith(("SELECT", "SET TRANSACTION READ ONLY")) for statement in statements
    )
    assert health["pending"] == 0
    with factory() as db:
        assert db.get(Job, selected).state == "done"
        assert db.get(Job, selected).attempts == 1
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_settlements")).scalar() == 1
        assert db.query(Worker).count() == 0
