"""Existing synthetic captures still settle while new checkout admission is closed."""

import json
from datetime import datetime

import pytest
import test_custom_design_advances as advances
import test_custom_design_balances as balances
import test_savings_api as savings
from test_financial_api import db as db
from test_financial_api import jewellery, jewellery_verify, online, verify, webhook
from test_financial_api import provider as provider

import checkout_availability as availability
import custom_design_api
import custom_design_balance
import savings_api
from custom_design_balance_models import CustomDesignBalanceEntry
from custom_design_payments import CustomDesignAdvance
from models import OrderSnapshot, Product
from rewards_vouchers_models import GiftVoucherEntry, RewardAccount, RewardEntry
from savings_models import SavingsEntry


@pytest.fixture(autouse=True)
def open_policy(monkeypatch):
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_ENABLED", "1")
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_PAUSED", "0")
    monkeypatch.setattr(
        availability, "_utc_now", lambda: datetime.fromisoformat("2027-01-04T07:00:00+00:00")
    )


def close_policy(monkeypatch, paused):
    monkeypatch.setattr(
        availability, "_utc_now", lambda: datetime.fromisoformat("2027-01-09T07:00:00+00:00")
    )
    if paused:
        monkeypatch.setenv("CHECKOUT_COVERED_HOURS_PAUSED", "1")


@pytest.mark.parametrize("paused", [False, True])
def test_voucher_verification_and_duplicate_webhook_remain_available(
    client, auth_headers, provider, db, monkeypatch, paused
):
    row, proof = online(client, auth_headers, provider)
    close_policy(monkeypatch, paused)
    assert client.post(f"/vouchers/{row['id']}/checkout", headers=auth_headers).status_code == 409
    invalid = proof | {"razorpay_signature": "1" * 64}
    assert verify(client, auth_headers, row, invalid).status_code == 400
    assert db.query(GiftVoucherEntry).count() == 0
    for _ in range(2):
        response = verify(client, auth_headers, row, proof)
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "active"
        response = webhook(client, proof["razorpay_order_id"], proof["razorpay_payment_id"])
        assert response.status_code == 200, response.text
    assert db.query(GiftVoucherEntry).count() == 1
    assert len(provider.orders) == 1


@pytest.mark.parametrize("paused", [False, True])
def test_main_verification_and_webhook_keep_one_time_settlement(
    client, auth_headers, provider, db, monkeypatch, paused
):
    order, _, product_id = jewellery(client, auth_headers, db)
    close_policy(monkeypatch, paused)
    response, proof = jewellery_verify(client, auth_headers, provider, order)
    assert response.status_code == 200, response.text
    for _ in range(2):
        response = client.post("/payments/razorpay/verify", headers=auth_headers, json=proof)
        assert response.status_code == 200, response.text
        response = client.post(
            "/payments/razorpay/webhook",
            headers={"x-razorpay-signature": "synthetic"},
            content=json.dumps(
                {
                    "event": "payment.captured",
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": proof["razorpay_payment_id"],
                                "order_id": proof["razorpay_order_id"],
                            }
                        }
                    },
                }
            ),
        )
        assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(Product, product_id).stock_quantity == 9
    assert db.get(OrderSnapshot, order["local_order_id"]).payment_status == "verified"
    assert db.query(RewardAccount).one().balance_points == 10
    assert db.query(RewardEntry).count() == 1
    assert len(provider.orders) == 1


@pytest.mark.parametrize("paused", [False, True])
def test_savings_existing_payment_still_posts_once_after_closing(
    client, auth_headers, provider, db, monkeypatch, paused
):
    monkeypatch.setattr(savings_api, "ENABLED", True)
    scheme = savings.scheme(client, auth_headers)
    payment = savings.payment(client, auth_headers, scheme, mode="razorpay")
    order = savings.open_checkout(client, auth_headers, payment)
    payment_id = provider.capture(order["order_id"])
    close_policy(monkeypatch, paused)
    assert (
        client.post(f"/savings/payments/{payment['id']}/checkout", headers=auth_headers).status_code
        == 409
    )
    proof = {
        "razorpay_order_id": order["order_id"],
        "razorpay_payment_id": payment_id,
        "razorpay_signature": "0" * 64,
    }
    for _ in range(2):
        response = client.post(
            f"/savings/payments/{payment['id']}/verify", headers=auth_headers, json=proof
        )
        assert response.status_code == 200, response.text
        response = savings.send_webhook(
            client, savings.webhook_payload(order["order_id"], payment_id)
        )
        assert response.status_code == 200, response.text
    assert db.query(SavingsEntry).count() == 1
    assert len(provider.orders) == 1


@pytest.mark.parametrize("paused", [False, True])
def test_custom_advance_verification_remains_available_after_closing(
    client, auth_headers, admin_headers, provider, db, monkeypatch, paused
):
    monkeypatch.setattr(custom_design_api, "ENABLED", True)
    row, _ = advances.accepted(client, auth_headers, admin_headers)
    response = advances.open_checkout(client, auth_headers, row)
    assert response.status_code == 200, response.text
    order = response.json()
    payment_id = provider.capture(order["order_id"])
    close_policy(monkeypatch, paused)
    assert advances.open_checkout(client, auth_headers, row).status_code == 409
    for _ in range(2):
        response = advances.verify(
            client,
            auth_headers,
            row,
            razorpay_order_id=order["order_id"],
            razorpay_payment_id=payment_id,
        )
        assert response.status_code == 200, response.text
        response = advances.webhook(
            client, entity={"id": payment_id, "order_id": order["order_id"]}
        )
        assert response.status_code == 200, response.text
    assert db.query(CustomDesignAdvance).count() == 1
    assert len(provider.orders) == 1


@pytest.mark.parametrize("paused", [False, True])
def test_custom_balance_verification_remains_available_after_closing(
    client, auth_headers, admin_headers, provider, db, monkeypatch, paused
):
    monkeypatch.setattr(custom_design_api, "ENABLED", True)
    monkeypatch.setattr(custom_design_balance, "ENABLED", True)
    monkeypatch.setattr(custom_design_balance, "ONLINE", True)
    row, quote = balances.setup(client, auth_headers, admin_headers)
    response = balances.request(client, auth_headers, row, quote, mode="razorpay")
    assert response.status_code == 200, response.text
    response = balances.checkout(client, auth_headers, row)
    assert response.status_code == 200, response.text
    order = response.json()
    payment_id = provider.capture(order["order_id"])
    close_policy(monkeypatch, paused)
    assert balances.checkout(client, auth_headers, row).status_code == 409
    for _ in range(2):
        response = balances.verify(client, auth_headers, row, order["order_id"], payment_id)
        assert response.status_code == 200, response.text
        response = balances.webhook(client, order["order_id"], payment_id)
        assert response.status_code == 200, response.text
    assert db.query(CustomDesignBalanceEntry).count() == 1
    assert len(provider.orders) == 1
