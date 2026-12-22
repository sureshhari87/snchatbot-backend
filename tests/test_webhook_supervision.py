"""Synthetic lifecycle and queue-health tests; no remote database or alert delivery."""

import json
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import event, text

import main
import webhook_inbox_supervision as supervision
from tests.test_webhook_inbox import NOW, SETTINGS, payload, save
from tests.test_webhook_inbox import factory as factory
from tests.test_webhook_inbox_postgres import inbox_postgres as inbox_postgres
from webhook_inbox_models import WebhookInboxJob as Job
from webhook_inbox_models import WebhookInboxWorker as Worker
from webhook_inbox_worker import claim_one, heartbeat, process_claim, run_one


def test_health_is_scope_limited_and_tracks_age_and_expired_leases(factory):
    waiting = save(factory, now=NOW - timedelta(seconds=400))[0]
    expired = save(factory, payload(payment="pay_expired"), "evt_expired")[0]
    dead = save(factory, payload(payment="pay_dead"), "evt_dead")[0]
    save(
        factory,
        payload(payment="pay_foreign"),
        "evt_foreign",
        settings=replace(SETTINGS, scope="other:test"),
        now=NOW - timedelta(days=1),
    )
    with factory() as db:
        db.get(Job, waiting).state = "retry"
        db.get(Job, expired).state = "processing"
        db.get(Job, expired).lease_until = NOW - timedelta(seconds=1)
        db.get(Job, dead).state = "dead_letter"
        db.commit()
        health = supervision.queue_health(db, SETTINGS, NOW)
    assert health == dict(
        pending=1,
        processing=1,
        dead_letter=1,
        expired_leases=1,
        oldest_pending_seconds=400,
        worker_age_seconds=None,
        worker_recent=False,
    )
    assert supervision.health_alerts(health, 300) == {
        supervision.PREFIX + key
        for key in ("backlog", "worker_stale", "dead_letter", "lease_expired")
    }


@pytest.mark.parametrize("age,recent", [(0, True), (300, True), (301, False), (-10, False)])
def test_heartbeat_age_and_future_clock_guard(factory, age, recent):
    heartbeat(factory, SETTINGS, "a" * 32, NOW - timedelta(seconds=age))
    with factory() as db:
        health = supervision.queue_health(db, SETTINGS, NOW)
    assert health["worker_recent"] is recent
    assert health["worker_age_seconds"] == max(0, age)


def test_monitor_only_reads_and_never_creates_a_heartbeat(factory):
    save(factory)
    statements, sent = [], []
    engine = factory.kw["bind"]

    def observed(conn, cursor, statement, params, context, executemany):
        statements.append(statement.strip().upper())

    event.listen(engine, "before_cursor_execute", observed)
    try:
        health = supervision.monitor_once(
            factory,
            SETTINGS,
            supervision.AlertGate(),
            lambda *args, **kwargs: sent.append((args, kwargs)),
            now=NOW,
        )
    finally:
        event.remove(engine, "before_cursor_execute", observed)
    assert health["pending"] == 1
    assert statements and all(statement.startswith("SELECT") for statement in statements)
    assert sent[0][0] == (supervision.PREFIX + "worker_stale",)
    with factory() as db:
        assert db.query(Worker).count() == 0
        assert db.query(Job).one().attempts == 0


def test_alert_repeat_recovery_and_failed_send_are_bounded(monkeypatch):
    sent, logs = [], []
    monkeypatch.setattr(supervision, "report", lambda event, **values: logs.append((event, values)))
    gate = supervision.AlertGate(60)
    issue = supervision.PREFIX + "backlog"

    def unavailable(*args, **kwargs):
        sent.append((args, kwargs))
        raise RuntimeError("private provider response")

    values = {"pending": 3, "email": "private@example.invalid", "worker_age_seconds": None}
    assert gate.observe({issue}, values, unavailable, NOW) == 1
    assert gate.observe({issue}, values, unavailable, NOW + timedelta(seconds=59)) == 0
    assert gate.observe({issue}, values, unavailable, NOW + timedelta(seconds=60)) == 1
    assert gate.observe(set(), values, unavailable, NOW + timedelta(seconds=61)) == 0
    assert gate.observe({issue}, values, unavailable, NOW + timedelta(seconds=62)) == 1
    assert all(call[1]["payload"] == {"pending": 3} for call in sent)
    assert "private" not in json.dumps(logs)
    assert all(item[1]["remote_delivery_confirmed"] is False for item in logs)
    with pytest.raises(ValueError):
        gate.observe({"arbitrary private event"}, values, unavailable, NOW)


def test_clock_rewind_does_not_suppress_alerts():
    gate, send = supervision.AlertGate(), Mock(return_value=True)
    issue = supervision.PREFIX + "dead_letter"
    gate.observe({issue}, {}, send, NOW)
    assert gate.observe({issue}, {}, send, NOW - timedelta(seconds=1)) == 1


def test_database_unavailable_is_generic_and_monitor_can_continue(monkeypatch):
    factory = Mock(side_effect=RuntimeError("private database credentials"))
    send, logs = Mock(), []
    monkeypatch.setattr(supervision, "report", lambda *args, **kwargs: logs.append((args, kwargs)))
    result = supervision.monitor_once(factory, SETTINGS, supervision.AlertGate(), send, now=NOW)
    assert result == {}
    send.assert_called_once_with(
        supervision.PREFIX + "database_unavailable", severity="error", payload={}
    )
    assert "private" not in json.dumps(logs)


def test_monitor_repeat_loop_is_bounded_and_stop_is_respected(monkeypatch):
    once, sleep = Mock(), Mock()
    monkeypatch.setattr(supervision, "monitor_once", once)
    assert (
        supervision.run_monitor(
            Mock(), SETTINGS, Mock(), supervision.StopFlag(), max_cycles=2, sleep=sleep
        )
        == 2
    )
    assert once.call_count == 2 and sleep.call_count == 1
    assert (
        supervision.run_monitor(
            Mock(), SETTINGS, Mock(), supervision.StopFlag(True), max_cycles=2, sleep=sleep
        )
        == 0
    )
    assert once.call_count == 2


def test_worker_finishes_selected_job_and_removes_only_its_heartbeat(factory, monkeypatch):
    other = save(factory, payload(payment="pay_other"), "evt_other")[0]
    selected = save(factory)[0]
    heartbeat(factory, SETTINGS, "a" * 32, NOW)
    monkeypatch.setattr(
        supervision,
        "run_one",
        lambda f, s, h, **kwargs: run_one(f, s, h, NOW, allow_sqlite=True, **kwargs),
    )
    handler = Mock(return_value={"status": "idempotent"})
    assert (
        supervision.run_worker(
            factory,
            SETTINGS,
            handler,
            supervision.StopFlag(),
            event_id=selected,
            max_cycles=3,
            sleep=Mock(),
        )
        == 1
    )
    with factory() as db:
        assert db.get(Job, selected).state == "done"
        assert db.get(Job, other).state == "pending"
        assert db.get(Job, other).attempts == 0
        assert [row.id for row in db.query(Worker).all()] == ["a" * 32]


def test_worker_shutdown_waits_for_current_handler(factory, monkeypatch):
    selected = save(factory)[0]
    stop = supervision.StopFlag()
    monkeypatch.setattr(
        supervision,
        "run_one",
        lambda f, s, h, **kwargs: run_one(f, s, h, NOW, allow_sqlite=True, **kwargs),
    )

    def finish(db, value):
        stop.request()
        db.execute(text("INSERT INTO synthetic_effects VALUES ('finished', 1)"))
        return {"status": "finalized"}

    assert (
        supervision.run_worker(
            factory, SETTINGS, finish, stop, event_id=selected, max_cycles=3, sleep=Mock()
        )
        == 1
    )
    with factory() as db:
        assert db.get(Job, selected).state == "done"
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 1
        assert db.query(Worker).count() == 0


def test_supervisor_restart_preserves_business_commit(factory, monkeypatch):
    selected = save(factory)[0]

    class Crash(BaseException):
        pass

    def settle(db, value):
        db.execute(text("INSERT INTO synthetic_effects VALUES ('one', 1) ON CONFLICT DO NOTHING"))
        return {"status": "idempotent"}

    def crash():
        raise Crash()

    def interrupted(f, s, h, **kwargs):
        claim = claim_one(f, s, NOW, allow_sqlite=True, **kwargs)
        return process_claim(f, s, claim, h, NOW, after_business_commit=crash)

    monkeypatch.setattr(supervision, "run_one", interrupted)
    with pytest.raises(Crash):
        supervision.run_worker(
            factory, SETTINGS, settle, supervision.StopFlag(), event_id=selected, max_cycles=1
        )
    monkeypatch.setattr(
        supervision,
        "run_one",
        lambda f, s, h, **kwargs: run_one(
            f, s, h, NOW + timedelta(seconds=121), allow_sqlite=True, **kwargs
        ),
    )
    assert (
        supervision.run_worker(
            factory, SETTINGS, settle, supervision.StopFlag(), event_id=selected, max_cycles=1
        )
        == 1
    )
    with factory() as db:
        assert db.get(Job, selected).attempts == 2
        assert db.get(Job, selected).state == "done"
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 1
        assert db.query(Worker).count() == 0


@pytest.mark.parametrize(
    "change", [{"enabled": False}, {"scope": "production:live"}, {"scope": "other:test"}]
)
def test_unapproved_scope_or_disabled_service_never_accesses_database(change):
    factory = Mock(side_effect=AssertionError("Database access forbidden"))
    settings = replace(SETTINGS, **change)
    with pytest.raises(ValueError):
        supervision.run_worker(
            factory, settings, Mock(), supervision.StopFlag(), event_id="a" * 32, max_cycles=1
        )
    with pytest.raises(ValueError):
        supervision.run_monitor(factory, settings, Mock(), supervision.StopFlag(), max_cycles=1)
    factory.assert_not_called()


@pytest.mark.parametrize(
    "interval,cycles", [(0, 1), (float("nan"), 1), (2, None), (2, 0), (2, 301)]
)
def test_invalid_bounds_never_start(interval, cycles):
    with pytest.raises(ValueError):
        supervision.run_worker(
            Mock(),
            SETTINGS,
            Mock(),
            supervision.StopFlag(),
            event_id="a" * 32,
            interval=interval,
            max_cycles=cycles,
        )


def test_monitoring_payload_uses_only_reviewed_metrics():
    safe = {key: 3 for key in supervision.METRICS}
    assert (
        main.safe_monitoring_metadata({**safe, "phone": "private", "inbox_id": "private"}) == safe
    )
    assert supervision.ALERT_EVENTS <= main.PAYMENT_MONITORING_EVENTS


@pytest.mark.parametrize("event", sorted(supervision.ALERT_EVENTS))
def test_queue_alert_sentry_scrubber_retains_metrics_but_not_private_context(event):
    safe = main.scrub_sentry_event(
        {
            "message": event,
            "request": {"headers": {"Authorization": "private-token"}},
            "extra": {
                "snchatbot": {
                    "pending": 2,
                    "worker_age_seconds": 301,
                    "email": "private@example.invalid",
                    "inbox_id": "private-id",
                    "payload": {"secret": "private-value"},
                }
            },
        },
        {},
    )
    assert safe["message"] == event
    assert safe["extra"]["snchatbot"] == {"pending": 2, "worker_age_seconds": 301}
    assert "private" not in json.dumps(safe)


def test_stopped_worker_does_not_open_a_session():
    factory = Mock(side_effect=AssertionError("Stopped worker opened a database"))
    assert (
        supervision.run_worker(
            factory, SETTINGS, Mock(), supervision.StopFlag(True), event_id="a" * 32, max_cycles=1
        )
        == 0
    )
    factory.assert_not_called()


@pytest.mark.parametrize(
    "changes,identity", [({"worker_enabled": False}, "a" * 32), ({}, "pay_invalid")]
)
def test_disabled_worker_or_missing_internal_identity_stops_before_database(changes, identity):
    factory = Mock(side_effect=AssertionError("Unapproved worker opened a database"))
    with pytest.raises(ValueError):
        supervision.run_worker(
            factory,
            replace(SETTINGS, **changes),
            Mock(),
            supervision.StopFlag(),
            event_id=identity,
            max_cycles=1,
        )
    factory.assert_not_called()


def test_fatal_worker_cycle_propagates_for_supervisor_restart_and_cleans_heartbeat(
    factory, monkeypatch
):
    monkeypatch.setattr(supervision, "run_one", Mock(side_effect=RuntimeError("synthetic failure")))
    with pytest.raises(RuntimeError):
        supervision.run_worker(
            factory, SETTINGS, Mock(), supervision.StopFlag(), event_id="a" * 32, max_cycles=1
        )
    with factory() as db:
        assert db.query(Worker).count() == 0


def test_postgres_monitor_uses_readonly_transaction_and_leaves_jobs_unchanged(inbox_postgres):
    selected = save(inbox_postgres, now=NOW - timedelta(seconds=600))[0]
    statements = []
    engine = inbox_postgres.kw["bind"]

    def observed(conn, cursor, statement, params, context, executemany):
        statements.append(statement.strip().upper())

    event.listen(engine, "before_cursor_execute", observed)
    try:
        health = supervision.monitor_once(
            inbox_postgres, SETTINGS, supervision.AlertGate(), Mock(), now=NOW
        )
    finally:
        event.remove(engine, "before_cursor_execute", observed)
    assert statements[0] == "SET TRANSACTION READ ONLY"
    assert all(
        statement.startswith(("SELECT", "SET TRANSACTION READ ONLY")) for statement in statements
    )
    assert health["pending"] == 1 and health["oldest_pending_seconds"] == 600
    with inbox_postgres() as db:
        assert db.get(Job, selected).attempts == 0
        assert db.get(Job, selected).state == "pending"
        assert db.query(Worker).count() == 0
