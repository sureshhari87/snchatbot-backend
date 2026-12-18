"""Queue settlement through existing financial handlers using an in-memory provider."""

import json
from datetime import timedelta

import pytest
from sqlalchemy.orm import sessionmaker
from test_financial_api import db as db
from test_financial_api import jewellery
from test_financial_api import provider as provider

import main
from models import OrderSnapshot, Product
from rewards_vouchers_models import RewardAccount, RewardEntry, RewardVoucherHold
from webhook_inbox import InboxSettings, persist, utc_now
from webhook_inbox_models import WebhookInboxJob
from webhook_inbox_worker import claim_one, process_claim, run_one

SETTINGS = InboxSettings(enabled=True, worker_enabled=True)


def enqueue_checkout(client, headers, db, provider, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "1")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_synthetic_inbox")
    product = db.query(Product).first()
    added = client.post("/cart", headers=headers, json={"product_id": product.id})
    assert added.status_code == 200, added.text
    cart = added.json()
    checkout, _, product_id = jewellery(
        client,
        headers,
        db,
        items=[
            {
                "product_id": str(product.id),
                "backend_product_id": product.id,
                "cart_item_id": str(cart["id"]),
                "qty": 1,
            }
        ],
    )
    payment_id = provider.capture(checkout["order_id"])
    value = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "order_id": checkout["order_id"],
                }
            }
        },
    }
    response = client.post(
        "/payments/razorpay/webhook",
        content=json.dumps(value),
        headers={
            "x-razorpay-signature": "synthetic",
            "x-razorpay-event-id": "evt_synthetic_capture",
        },
    )
    assert response.status_code == 200, response.text
    assert db.get(Product, product_id).stock_quantity == 10
    assert db.get(OrderSnapshot, checkout["local_order_id"]).payment_status != "verified"
    factory = sessionmaker(bind=db.get_bind(), autoflush=False)
    return factory, checkout, product_id, value


def test_crash_after_actual_settlement_retries_without_duplicate_effects(
    client,
    auth_headers,
    verified_user,
    db,
    provider,
    monkeypatch,
):
    factory, checkout, product_id, value = enqueue_checkout(
        client, auth_headers, db, provider, monkeypatch
    )
    start = utc_now() + timedelta(seconds=1)
    claim = claim_one(factory, SETTINGS, start, allow_sqlite=True)

    class Crash(BaseException):
        pass

    def crash():
        raise Crash()

    with pytest.raises(Crash):
        process_claim(
            factory,
            SETTINGS,
            claim,
            main.apply_razorpay_webhook,
            start,
            after_business_commit=crash,
        )
    db.expire_all()
    assert db.get(OrderSnapshot, checkout["local_order_id"]).payment_status == "verified"
    assert db.get(Product, product_id).stock_quantity == 9
    assert client.get("/cart", headers=auth_headers).json() == []
    assert db.get(RewardAccount, verified_user.id).balance_points == 10
    count = db.query(RewardEntry).count()
    assert (
        run_one(
            factory,
            SETTINGS,
            main.apply_razorpay_webhook,
            start + timedelta(seconds=121),
            allow_sqlite=True,
        )
        == "done"
    )
    db.expire_all()
    assert db.get(Product, product_id).stock_quantity == 9
    assert db.get(RewardAccount, verified_user.id).balance_points == 10
    assert db.query(RewardEntry).count() == count
    assert db.query(OrderSnapshot).filter_by(order_reference=checkout["order_id"]).count() == 1
    job = db.get(WebhookInboxJob, claim.event_id)
    assert job.attempts == 2 and job.outcome == "idempotent"
    # A later real redelivery is acknowledged, not run through settlement again.
    response = client.post(
        "/payments/razorpay/webhook",
        content=json.dumps(value),
        headers={
            "x-razorpay-signature": "synthetic",
            "x-razorpay-event-id": "evt_synthetic_capture",
        },
    )
    assert response.status_code == 200
    assert db.query(WebhookInboxJob).count() == 1
    assert db.query(RewardEntry).count() == count


def test_amount_mismatch_does_not_settle_and_requires_review(
    client,
    auth_headers,
    db,
    provider,
    monkeypatch,
):
    factory, checkout, product_id, _ = enqueue_checkout(
        client, auth_headers, db, provider, monkeypatch
    )
    original = main.call_razorpay

    def wrong_amount(method, path, *args, **kwargs):
        status, entity = original(method, path, *args, **kwargs)
        if (
            path.startswith("payments/")
            and isinstance(entity, dict)
            and entity.get("entity") == "payment"
        ):
            entity = {**entity, "amount": entity["amount"] + 1}
        return status, entity

    monkeypatch.setattr(main, "call_razorpay", wrong_amount)
    assert (
        run_one(
            factory,
            SETTINGS,
            main.apply_razorpay_webhook,
            utc_now() + timedelta(seconds=1),
            allow_sqlite=True,
        )
        == "dead_letter"
    )
    db.expire_all()
    assert db.get(Product, product_id).stock_quantity == 10
    assert db.get(OrderSnapshot, checkout["local_order_id"]).payment_status != "verified"
    assert len(client.get("/cart", headers=auth_headers).json()) == 1
    assert db.query(RewardEntry).count() == 0


def test_refund_then_capture_keeps_financial_hold_and_rewards_unchanged(
    client,
    auth_headers,
    verified_user,
    db,
    provider,
    monkeypatch,
):
    factory, checkout, product_id, value = enqueue_checkout(
        client, auth_headers, db, provider, monkeypatch
    )
    start = utc_now() + timedelta(seconds=1)
    assert (
        run_one(factory, SETTINGS, main.apply_razorpay_webhook, start, allow_sqlite=True) == "done"
    )
    payment_id = value["payload"]["payment"]["entity"]["id"]
    provider.refunds["rfnd_Synthetic"] = dict(
        id="rfnd_Synthetic",
        entity="refund",
        payment_id=payment_id,
        amount=checkout["amount"],
        currency="INR",
        status="processed",
    )
    refund = {
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": provider.refunds["rfnd_Synthetic"],
            }
        },
    }
    with factory() as session:
        persist(session, json.dumps(refund).encode(), refund, "evt_refund", SETTINGS, now=start)
    assert (
        run_one(factory, SETTINGS, main.apply_razorpay_webhook, start, allow_sqlite=True) == "done"
    )
    db.expire_all()
    holds, entries = db.query(RewardVoucherHold).count(), db.query(RewardEntry).count()
    assert holds > 0
    assert db.get(RewardAccount, verified_user.id).balance_points == 10
    # Different bytes/event identity intentionally exercise financial idempotency too.
    later = {**value, "created_at": 123}
    with factory() as session:
        persist(
            session, json.dumps(later).encode(), later, "evt_later_capture", SETTINGS, now=start
        )
    assert (
        run_one(factory, SETTINGS, main.apply_razorpay_webhook, start, allow_sqlite=True) == "done"
    )
    db.expire_all()
    assert db.query(RewardVoucherHold).count() == holds
    assert db.query(RewardEntry).count() == entries
    assert db.get(RewardAccount, verified_user.id).balance_points == 10
    assert db.get(Product, product_id).stock_quantity == 9
