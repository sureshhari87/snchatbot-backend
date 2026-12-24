import hashlib
import hmac
import json
import runpy
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

import main
import webhook_inbox as inbox
from webhook_inbox_models import WebhookInboxEvent as Receipt
from webhook_inbox_models import WebhookInboxJob as Job
from webhook_inbox_models import WebhookInboxWorker as Worker
from webhook_inbox_worker import claim_one, heartbeat, process_claim, retry_delay, run_one

NOW = datetime(2026, 1, 1)
SETTINGS = inbox.InboxSettings(enabled=True, worker_enabled=True)


def payload(event="payment.captured", payment="pay_synthetic"):
    return {
        "event": event,
        "account_id": "acc_synthetic",
        "payload": {
            "payment": {
                "entity": {
                    "id": payment,
                    "order_id": "order_synthetic",
                    "amount": 12300,
                    "currency": "INR",
                    "status": "captured",
                    "email": "private@example.test",
                    "contact": "private-phone",
                    "notes": {"secret": "private-note"},
                }
            }
        },
    }


def save(factory, value=None, key="evt_synthetic", settings=SETTINGS, now=NOW):
    value = value or payload()
    with factory() as db:
        return inbox.persist(db, json.dumps(value).encode(), value, key, settings, now=now)


@pytest.fixture
def factory(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "inbox.sqlite"))
    for model in (Receipt, Job, Worker):
        model.__table__.create(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE synthetic_effects (id TEXT PRIMARY KEY, value INT)"))
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


def test_receipt_and_job_commit_privately(factory):
    identity, duplicate = save(factory)
    assert not duplicate
    with factory() as db:
        receipt, job = db.get(Receipt, identity), db.get(Job, identity)
        assert job.state == "pending" and job.attempts == 0
        assert receipt.body_sha256 == hashlib.sha256(json.dumps(payload()).encode()).hexdigest()
        assert "private" not in receipt.payload_json
        assert "signature" not in receipt.payload_json
        assert json.loads(receipt.payload_json)["payload"]["payment"]["entity"]["amount"] == 12300


def test_duplicate_event_body_and_scope(factory):
    first = save(factory)[0]
    assert save(factory) == (first, True)
    assert save(factory, key="another_header") == (first, True)
    other = replace(SETTINGS, scope="staging:test")
    assert save(factory, settings=other)[0] != first
    with pytest.raises(inbox.InboxCollision):
        save(factory, payload(payment="pay_changed"))
    with factory() as db:
        assert db.query(Receipt).count() == db.query(Job).count() == 2


def test_missing_header_uses_raw_hash(factory):
    identity = save(factory, key=None)[0]
    assert save(factory, key=None) == (identity, True)
    with factory() as db:
        assert db.get(Receipt, identity).event_key.startswith("body:")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE razorpay_inbox_events SET event_name='changed'",
        "DELETE FROM razorpay_inbox_events",
    ],
)
def test_receipts_immutable(factory, statement):
    save(factory)
    with factory() as db, pytest.raises(DBAPIError):
        db.execute(text(statement))


def test_failed_commit_is_not_acknowledged(factory, monkeypatch):
    with factory() as db:
        monkeypatch.setattr(db, "commit", lambda: (_ for _ in ()).throw(RuntimeError("private")))
        with pytest.raises(RuntimeError):
            inbox.persist(db, b"raw", payload(), "evt_fail", SETTINGS)
        db.rollback()
    with factory() as db:
        assert db.query(Receipt).count() == db.query(Job).count() == 0
    assert not save(factory)[1]


def test_ambiguous_commit_redelivery_is_deduplicated(factory, monkeypatch):
    with factory() as db:
        commit = db.commit

        def uncertain():
            commit()
            raise RuntimeError("Connection lost after commit")

        monkeypatch.setattr(db, "commit", uncertain)
        with pytest.raises(RuntimeError):
            inbox.persist(db, json.dumps(payload()).encode(), payload(), "evt_synthetic", SETTINGS)
    assert save(factory)[1]
    with factory() as db:
        assert db.query(Job).count() == 1


def test_default_disabled_never_opens_session():
    def forbidden():
        pytest.fail("Disabled worker accessed storage")

    settings = inbox.InboxSettings()
    assert run_one(forbidden, settings, forbidden) == "idle"
    heartbeat(forbidden, settings, "synthetic")


@pytest.mark.parametrize("arguments,expected", [([], 0), (["--run"], 2)])
def test_worker_cli_does_nothing_without_explicit_activation(monkeypatch, arguments, expected):
    script = Path(__file__).resolve().parents[1] / "scripts/webhook_inbox_worker.py"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "0")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "0")
    monkeypatch.setattr(sys, "argv", [str(script), *arguments])
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(script), run_name="__main__")
    assert result.value.code == expected


def test_worker_requires_postgres_outside_explicit_tests(factory):
    save(factory)
    with pytest.raises(ValueError):
        claim_one(factory, SETTINGS, NOW)


def test_leases_expiry_scope_and_fencing(factory):
    identity = save(factory)[0]
    assert claim_one(factory, replace(SETTINGS, scope="other:test"), NOW, allow_sqlite=True) is None
    first = claim_one(factory, SETTINGS, NOW, allow_sqlite=True)
    assert first.event_id == identity
    assert claim_one(factory, SETTINGS, NOW, allow_sqlite=True) is None
    second = claim_one(factory, SETTINGS, NOW + timedelta(seconds=121), allow_sqlite=True)
    assert second.token != first.token
    assert (
        process_claim(factory, SETTINGS, first, lambda *_: pytest.fail("Stale claim executed"))
        == "stale_claim"
    )
    assert (
        process_claim(factory, SETTINGS, second, lambda *_: {"status": "idempotent"}, NOW) == "done"
    )
    assert claim_one(factory, SETTINGS, NOW + timedelta(days=1), allow_sqlite=True) is None


@pytest.mark.parametrize(
    "failure,expected",
    [
        (RuntimeError("private"), "retry"),
        (HTTPException(502, "private"), "retry"),
        (HTTPException(429, "private"), "retry"),
        (HTTPException(408, "private"), "retry"),
        (HTTPException(409, "private"), "dead_letter"),
    ],
)
def test_errors_are_bounded_and_sanitized(factory, caplog, failure, expected):
    identity = save(factory)[0]
    claim = claim_one(factory, SETTINGS, NOW, allow_sqlite=True)

    def fail(db, value):
        db.execute(text("INSERT INTO synthetic_effects VALUES ('rollback', 1)"))
        raise failure

    assert process_claim(factory, SETTINGS, claim, fail, NOW) == expected
    with factory() as db:
        row = db.get(Job, identity)
        assert "private" not in (row.error_category or "")
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 0
        if expected == "retry":
            assert NOW + timedelta(seconds=5) <= row.due_at <= NOW + timedelta(seconds=6)
    assert "private" not in caplog.text


def test_retry_exhaustion_and_crash_exhaustion(factory):
    identity = save(factory)[0]
    settings = replace(SETTINGS, max_attempts=2)

    def fail(*_):
        return {"status": "unmatched"}

    assert run_one(factory, settings, fail, NOW, allow_sqlite=True) == "retry"
    assert (
        run_one(factory, settings, fail, NOW + timedelta(days=1), allow_sqlite=True)
        == "dead_letter"
    )
    assert run_one(factory, settings, fail, NOW + timedelta(days=2), allow_sqlite=True) == "idle"
    other = save(factory, payload(payment="pay_other"), "evt_other")[0]
    settings = replace(settings, max_attempts=1)
    assert claim_one(factory, settings, NOW, allow_sqlite=True).event_id == other
    assert claim_one(factory, settings, NOW + timedelta(days=1), allow_sqlite=True) is None
    with factory() as db:
        assert db.get(Job, identity).attempts == 2
        assert db.get(Job, other).state == "dead_letter"


def test_crash_between_business_commit_and_queue_commit(factory):
    identity = save(factory)[0]
    calls = []

    def settle(db, value):
        calls.append(1)
        db.execute(
            text("INSERT INTO synthetic_effects VALUES ('one-payment', 1) ON CONFLICT DO NOTHING")
        )
        return {"status": "finalized" if len(calls) == 1 else "idempotent"}

    class Crash(BaseException):
        pass

    def crash():
        raise Crash()

    claim = claim_one(factory, SETTINGS, NOW, allow_sqlite=True)
    with pytest.raises(Crash):
        process_claim(factory, SETTINGS, claim, settle, NOW, after_business_commit=crash)
    with factory() as db:
        assert db.get(Job, identity).state == "processing"
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 1
    assert (
        run_one(factory, SETTINGS, settle, NOW + timedelta(seconds=121), allow_sqlite=True)
        == "done"
    )
    with factory() as db:
        assert db.get(Job, identity).attempts == 2
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 1


def test_retry_backoff_is_capped():
    assert retry_delay(SETTINGS, 1, lambda: 0) == 5
    assert retry_delay(SETTINGS, 1, lambda: 1) == 6
    assert retry_delay(SETTINGS, 30, lambda: 1) == 900


def test_selected_receipt_never_claims_other_due_jobs(factory):
    other = save(factory, payload(payment="pay_other"), "evt_other", now=NOW - timedelta(days=1))[0]
    selected = save(factory)[0]
    seen = []

    def handler(db, value):
        seen.append(value["id"])
        return {"status": "idempotent"}

    assert run_one(factory, SETTINGS, handler, NOW, allow_sqlite=True, event_id=selected) == "done"
    assert run_one(factory, SETTINGS, handler, NOW, allow_sqlite=True, event_id=selected) == "idle"
    assert seen == ["evt_synthetic"]
    with factory() as db:
        assert db.get(Job, selected).state == "done"
        assert db.get(Job, other).state == "pending"
        assert db.get(Job, other).attempts == 0


def test_missing_or_wrong_scope_receipt_does_not_fall_back(factory):
    other = save(factory)[0]

    def forbidden(*_):
        pytest.fail("Unapproved handler executed")

    assert (
        run_one(factory, SETTINGS, forbidden, NOW, allow_sqlite=True, event_id="0" * 32) == "idle"
    )
    assert (
        run_one(
            factory,
            replace(SETTINGS, scope="other:test"),
            forbidden,
            NOW,
            allow_sqlite=True,
            event_id=other,
        )
        == "idle"
    )
    with factory() as db:
        assert db.get(Job, other).attempts == 0


def test_invalid_receipt_id_stops_before_database_access():
    def forbidden():
        pytest.fail("Invalid receipt opened a database session")

    with pytest.raises(ValueError):
        claim_one(forbidden, SETTINGS, NOW, allow_sqlite=True, event_id="pay_synthetic")


@pytest.mark.parametrize("outcome", ["unmatched", "finalization_failed", "failed", "unknown", None])
def test_nonterminal_results_are_not_acknowledged_as_completed(factory, outcome):
    identity = save(factory)[0]

    def pending(db, value):
        db.execute(text("INSERT INTO synthetic_effects VALUES ('rollback', 1)"))
        return {"status": outcome}

    assert run_one(factory, SETTINGS, pending, NOW, allow_sqlite=True) == "retry"
    with factory() as db:
        assert db.get(Job, identity).completed_at is None
        assert db.execute(text("SELECT COUNT(*) FROM synthetic_effects")).scalar() == 0


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "bad"},
        {"max_attempts": 0},
        {"lease_seconds": 0},
        {"retry_seconds": 0},
    ],
)
def test_invalid_settings_rejected(change):
    with pytest.raises(ValueError):
        replace(SETTINGS, **change)


@pytest.fixture
def queued_client(client, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_synthetic")
    monkeypatch.setattr(main, "RAZORPAY_WEBHOOK_SECRET", "synthetic-webhook-secret")
    monkeypatch.setattr(
        main, "apply_razorpay_webhook", lambda *_: pytest.fail("Ingress processed payment")
    )
    return client


def post(client, value=None, signature=None, event="evt_route"):
    raw = json.dumps(value or payload()).encode()
    signature = (
        signature
        if signature is not None
        else hmac.new(b"synthetic-webhook-secret", raw, hashlib.sha256).hexdigest()
    )
    return client.post(
        "/payments/razorpay/webhook",
        content=raw,
        headers={
            "x-razorpay-signature": signature,
            "x-razorpay-event-id": event,
            "content-type": "application/json",
        },
    )


def test_signed_ingress_queues_only_and_deduplicates(queued_client, db):
    assert post(queued_client).status_code == 200
    assert post(queued_client).status_code == 200
    assert db.query(Receipt).count() == db.query(Job).count() == 1


def test_bad_signature_never_persists(queued_client, db):
    assert post(queued_client, signature="bad").status_code == 401
    assert db.query(Receipt).count() == 0


def test_ingress_conflict_and_invalid_envelope(queued_client, db):
    assert post(queued_client).status_code == 200
    assert post(queued_client, payload(payment="pay_different")).status_code == 409
    assert post(queued_client, {"event": "bad\nname"}).status_code == 400
    assert db.query(Receipt).count() == 1


def test_ingress_storage_failure_is_retryable(queued_client, db, monkeypatch):
    def failed(*_args, **_kwargs):
        raise RuntimeError("private-storage-error")

    monkeypatch.setattr(inbox, "persist", failed)
    response = post(queued_client)
    assert response.status_code == 503
    assert "private" not in response.text


def test_inbox_health_and_missing_schema(factory, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_synthetic")
    settings = replace(inbox.settings_from_env(), worker_enabled=True)
    with factory() as db:
        assert inbox.dependency_status(db)["status"] == "degraded"
    heartbeat(factory, settings, "a" * 32)
    with factory() as db:
        assert inbox.dependency_status(db)["worker_recent"] is True
    heartbeat(factory, settings, "a" * 32, inbox.utc_now() - timedelta(days=1))
    with factory() as db:
        assert inbox.dependency_status(db)["worker_recent"] is False


def test_disabled_old_schema_readiness(client, db, monkeypatch):
    monkeypatch.delenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", raising=False)
    for model in (Job, Worker, Receipt):
        model.__table__.drop(db.get_bind())
    assert main.database_dependency_status(db)["status"] == "ok"
    assert inbox.dependency_status(db)["status"] == "disabled"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    assert main.database_dependency_status(db)["status"] == "error"
    assert inbox.dependency_status(db)["status"] == "error"
