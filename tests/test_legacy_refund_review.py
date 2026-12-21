import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import legacy_refunds


def item(ref, amount, status="processed", payment="pay_fixture"):
    return dict(
        id=ref, entity="refund", payment_id=payment, currency="INR", amount=amount, status=status
    )


class Provider:
    def __init__(self, refunds, amount_refunded=None, **payment):
        self.refunds = refunds
        total = sum(r["amount"] for r in refunds if r["status"] == "processed")
        aggregate = total if amount_refunded is None else amount_refunded
        self.payment = {
            "id": "pay_fixture",
            "entity": "payment",
            "order_id": "order_fixture",
            "currency": "INR",
            "amount": 10000,
            "captured": True,
            "status": "refunded" if aggregate == 10000 else "captured",
            "amount_refunded": aggregate,
            "refund_status": "full" if aggregate == 10000 else "partial" if aggregate else None,
            **payment,
        }

    def call_razorpay(self, method, path, payload=None):
        assert method == "GET", "Refund audit must not initiate payment or refund"
        if path == "payments/pay_fixture":
            return 200, self.payment
        assert path == "payments/pay_fixture/refunds?count=100&skip=0"
        return 200, {"entity": "collection", "count": len(self.refunds), "items": self.refunds}


def reconcile(provider, event, refund):
    order = SimpleNamespace(order_reference="order_fixture", payment_reference="pay_fixture")
    return legacy_refunds.reconcile(provider, order, event, refund, "pay_fixture", 10000, "INR")


def test_partial():
    r = item("rfnd_first", 3000)
    status, evidence = reconcile(Provider([r]), "refund.processed", r)
    assert status == "partially_refunded"
    assert evidence["processed_paise"] == 3000


def test_distinct_processed_refunds_reach_full():
    r, s = item("rfnd_first", 3000), item("rfnd_second", 7000)
    status, evidence = reconcile(Provider([r, s]), "refund.processed", s)
    assert status == "refunded"
    assert evidence["processed_refunds"] == {r["id"]: 3000, s["id"]: 7000}


def test_pending_not_counted_as_processed():
    r, s = item("rfnd_first", 3000), item("rfnd_second", 7000, "pending")
    status, evidence = reconcile(Provider([r, s], amount_refunded=10000), "refund.created", s)
    assert status == "partially_refunded"
    assert evidence["processed_paise"] == 3000


def test_failed_refund_does_not_overwrite_partial():
    r, s = item("rfnd_first", 3000), item("rfnd_second", 7000, "failed")
    assert reconcile(Provider([r, s]), "refund.failed", s)[0] == "partially_refunded"


@pytest.mark.parametrize(
    "status,event,expected",
    [
        ("pending", "refund.created", "refund_pending"),
        ("failed", "refund.failed", "refund_failed"),
    ],
)
def test_no_processed_refunds(status, event, expected):
    r = item("rfnd_first", 3000, status)
    assert reconcile(Provider([r]), event, r)[0] == expected


@pytest.mark.parametrize(
    "case",
    [
        "wrong_order",
        "wrong_amount",
        "wrong_payment",
        "duplicate",
        "not_processed",
        "over_total",
        "missing_current",
        "aggregate_too_low",
        "event_amount_mismatch",
    ],
)
def test_invalid_evidence_rejected(case):
    r = item("rfnd_first", 3000)
    rows = [r]
    overrides = {}
    if case == "wrong_order":
        overrides["order_id"] = "order_other"
    elif case == "wrong_amount":
        overrides["amount"] = 11000
    elif case == "wrong_payment":
        rows = [item("rfnd_first", 3000, payment="pay_other")]
    elif case == "duplicate":
        rows = [r, dict(r)]
    elif case == "not_processed":
        rows = [item("rfnd_first", 3000, "pending")]
    elif case == "over_total":
        rows = [r, item("rfnd_second", 9000)]
    elif case == "missing_current":
        rows = [item("rfnd_other", 3000)]
    elif case == "aggregate_too_low":
        overrides["amount_refunded"] = 1000
    elif case == "event_amount_mismatch":
        r = dict(r, amount=5000)
    with pytest.raises(HTTPException) as caught:
        reconcile(Provider(rows, **overrides), "refund.processed", r)
    assert caught.value.status_code == 503


def test_webhook_distinct_refunds_and_duplicate_preserve_status(
    client, db, verified_user, monkeypatch
):
    import main
    from models import OrderSnapshot

    monkeypatch.setattr(main.financial_checkout, "ENABLED", False)
    monkeypatch.setattr(main.custom_design_api, "ENABLED", False)
    secret = "synthetic-webhook-test-only"
    monkeypatch.setattr(main, "RAZORPAY_WEBHOOK_SECRET", secret)
    order = OrderSnapshot(
        user_id=verified_user.id,
        order_reference="order_fixture",
        total=100,
        currency="INR",
        payment_reference="pay_fixture",
        payment_status="verified",
        source="razorpay_checkout",
    )
    db.add(order)
    db.commit()
    first, second = item("rfnd_first", 3000), item("rfnd_second", 7000)

    def send(event, kind, entity):
        raw = json.dumps({"event": event, "payload": {kind: {"entity": entity}}}).encode()
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return client.post(
            "/payments/razorpay/webhook",
            content=raw,
            headers={"x-razorpay-signature": signature, "Content-Type": "application/json"},
        )

    provider = Provider([first])
    monkeypatch.setattr(main, "call_razorpay", provider.call_razorpay)
    assert send("refund.processed", "refund", first).status_code == 200
    db.refresh(order)
    assert order.payment_status == "partially_refunded"
    assert main.order_raw_payload(order)["razorpay_refund_evidence"]["processed_paise"] == 3000

    provider = Provider([first, second])
    monkeypatch.setattr(main, "call_razorpay", provider.call_razorpay)
    assert send("refund.processed", "refund", second).status_code == 200
    db.refresh(order)
    assert order.payment_status == "refunded"
    assert main.order_raw_payload(order)["razorpay_refund_evidence"]["processed_paise"] == 10000
    assert send("refund.processed", "refund", first).status_code == 200
    assert (
        send(
            "payment.failed",
            "payment",
            {"id": "pay_fixture", "order_id": "order_fixture", "status": "failed"},
        ).status_code
        == 200
    )
    db.refresh(order)
    assert order.payment_status == "refunded"
    assert main.order_raw_payload(order)["razorpay_refund_evidence"]["processed_paise"] == 10000
