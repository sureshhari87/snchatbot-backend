import hashlib
import hmac
import json

import pytest

import main
from models import AppConfigEntry, CommerceCartItem, Product, User


def configure_delivery(db):
    db.add(
        AppConfigEntry(
            key="commerce.delivery_routes",
            value=json.dumps(
                [
                    {
                        "pin_prefix": "624",
                        "handling_days": 1,
                        "minimum_transit_days": 2,
                        "maximum_transit_days": 4,
                    }
                ]
            ),
            is_public=False,
        )
    )
    # Explicit synthetic readiness; never change runtime seed metadata.
    for product in db.query(Product).all():
        product.source_data = {
            **(product.source_data or {}),
            "readyToShip": True,
            "madeToOrder": False,
            "handlingDays": 0,
            "manufacturingDays": 0,
            "sizeAdjustmentDays": 0,
        }
    db.commit()


@pytest.mark.parametrize("pause_after_order", [False, True])
def test_catalogue_wishlist_cart_delivery_payment(
    client, auth_headers, db, monkeypatch, pause_after_order
):
    configure_delivery(db)
    product = db.query(Product).filter(Product.in_stock.is_(True)).first()
    stock = product.stock_quantity
    assert client.get(f"/products/{product.id}").json()["id"] == product.id
    assert (
        client.post("/wishlist", headers=auth_headers, json={"product_id": product.id}).status_code
        == 200
    )
    row = client.post(
        "/cart", headers=auth_headers, json={"product_id": product.id, "quantity": 1}
    ).json()
    assert row["product"]["id"] == product.id
    assert (
        client.post(
            "/delivery/quote",
            headers=auth_headers,
            json={
                "product_id": product.id,
                "destination_pin": "624401",
            },
        ).json()["serviceable"]
        is True
    )
    captured = {}

    def razorpay(method, path, payload=None):
        if method == "POST":
            captured.update(payload)
            return 200, {"id": "order_migration", **payload, "status": "created"}
        return 200, {
            "id": "pay_migration",
            "order_id": "order_migration",
            "status": "captured",
            "amount": captured["amount"],
            "currency": "INR",
        }

    monkeypatch.setattr(main, "RAZORPAY_KEY_ID", "rzp_test_key")
    monkeypatch.setattr(main, "RAZORPAY_KEY_SECRET", "test_secret")
    monkeypatch.setattr(main, "call_razorpay", razorpay)
    monkeypatch.setattr(main, "FIRESTORE_COMMERCE_ENABLED", True)
    response = client.post(
        "/payments/razorpay/orders",
        headers=auth_headers,
        json={
            "commerce_source": "fastapi",
            "delivery_address": {"postal_code": "624401"},
            "items": [
                {
                    "product_id": str(product.id),
                    "backend_product_id": product.id,
                    "qty": 1,
                    "cart_item_id": str(row["id"]),
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["server_calculated"] is True
    if pause_after_order:
        db.add(AppConfigEntry(key=main.CHECKOUT_PAUSE_CONFIG_KEY, value="true"))
        db.commit()
    signature = hmac.new(
        b"test_secret", b"order_migration|pay_migration", hashlib.sha256
    ).hexdigest()
    verify = {
        "razorpay_order_id": "order_migration",
        "razorpay_payment_id": "pay_migration",
        "razorpay_signature": signature,
    }
    for _ in range(2):
        response = client.post("/payments/razorpay/verify", headers=auth_headers, json=verify)
        assert response.status_code == 200, response.text
    db.refresh(product)
    assert product.stock_quantity == stock - 1
    assert client.get("/cart", headers=auth_headers).json() == []


def test_cart_ownership_and_unconfigured_delivery(client, auth_headers, db):
    product = db.query(Product).first()
    other = User(username="other", email="other@example.com", hashed_password="unused")
    db.add(other)
    db.flush()
    row = CommerceCartItem(user_id=other.id, product_id=product.id, quantity=1, options={})
    db.add(row)
    db.commit()
    assert (
        client.patch(f"/cart/{row.id}", headers=auth_headers, json={"quantity": 2}).status_code
        == 404
    )
    assert client.delete(f"/cart/{row.id}", headers=auth_headers).status_code == 404
    assert client.get("/cart").status_code == 401
    response = client.post(
        "/delivery/quote",
        headers=auth_headers,
        json={"product_id": product.id, "destination_pin": "624401"},
    )
    assert response.status_code == 503
    assert "configured" in response.json()["detail"]


def test_stock_and_delivery_rejection(client, auth_headers, db):
    configure_delivery(db)
    product = db.query(Product).first()
    response = client.post(
        "/delivery/quote",
        headers=auth_headers,
        json={"product_id": product.id, "destination_pin": "110001"},
    )
    assert response.status_code == 409
    product.stock_quantity = 0
    db.commit()
    assert (
        client.post("/cart", headers=auth_headers, json={"product_id": product.id}).status_code
        == 409
    )


@pytest.mark.parametrize("financial_enabled", [False, True])
@pytest.mark.parametrize("value", ["true", "unrecognised"])
def test_order_create_pause_stops_provider_calls(
    client, auth_headers, db, monkeypatch, financial_enabled, value
):
    db.add(AppConfigEntry(key=main.CHECKOUT_PAUSE_CONFIG_KEY, value=value))
    db.commit()

    def unexpected(*args, **kwargs):
        pytest.fail("Paused checkout must not reach the payment provider")

    monkeypatch.setattr(main, "RAZORPAY_KEY_ID", "rzp_test_pause_fixture")
    monkeypatch.setattr(main, "RAZORPAY_KEY_SECRET", "test-fixture-only")
    monkeypatch.setattr(main, "call_razorpay", unexpected)
    monkeypatch.setattr(main.financial_checkout, "ENABLED", financial_enabled)
    response = client.post(
        "/payments/razorpay/orders",
        headers=auth_headers,
        json={"commerce_source": "fastapi", "request_key": "pause-fixture"},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "New orders are temporarily paused. Please try again later."
    )


def test_config_can_reopen_checkout(db):
    entry = AppConfigEntry(key=main.CHECKOUT_PAUSE_CONFIG_KEY, value="true")
    db.add(entry)
    db.commit()
    with pytest.raises(main.HTTPException) as caught:
        main.require_new_checkout_open(db)
    assert caught.value.status_code == 503
    entry.value = "false"
    db.commit()
    main.require_new_checkout_open(db)
