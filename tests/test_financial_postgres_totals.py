"""PostgreSQL bigint SUM results must remain integer JSON audit values."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import Numeric, type_coerce
from sqlalchemy.sql.functions import coalesce
from sqlalchemy.sql.functions import sum as sql_sum
from test_financial_api import db as db
from test_financial_api import jewellery
from test_financial_api import provider as provider

import financial_checkout
import referrals
from models import OrderSnapshot, Product
from referral_models import ReferralCredit
from rewards_vouchers_models import RewardAccount, RewardEntry


@pytest.mark.parametrize("aggregate", [0, 100, Decimal("0"), Decimal("100")])
def test_post_returns_json_integer_for_referral_aggregate(monkeypatch, aggregate):
    class Totals:
        def query(self, expression):
            assert expression.name == "coalesce"
            return self

        def filter_by(self, **filters):
            assert filters == {"order_id": 17, "role": "referrer"}
            return self

        def scalar(self):
            return aggregate

    monkeypatch.setattr(financial_checkout, "settle", lambda *args, **kwargs: None)
    monkeypatch.setattr(referrals, "schema_available", lambda session: True)
    row = SimpleNamespace(
        id=4,
        user_id=7,
        order_id=17,
        reward_points=0,
        voucher_paise=0,
        quote_json=json.dumps({"reward_points_earned": 50}),
    )
    result = financial_checkout.post(Totals(), row, {}, {})
    encoded = json.dumps(result)
    assert type(result["referral_rewards_awarded"]) is int
    assert json.loads(encoded)["referral_rewards_awarded"] == int(aggregate)


@pytest.mark.parametrize("entry", ["verify", "webhook"])
def test_decimal_referral_sum_finalizes_and_replays_once(
    client, auth_headers, verified_user, db, provider, monkeypatch, entry
):
    original_query = db.query
    decimal_queries = []

    def postgres_query(*entities, **kwargs):
        if len(entities) == 1 and isinstance(entities[0], coalesce):
            first = tuple(entities[0].clauses)[0]
            if isinstance(first, sql_sum):
                column = tuple(first.clauses)[0]
                if column.shares_lineage(ReferralCredit.__table__.c.points_delta):
                    decimal_queries.append(True)
                    return original_query(type_coerce(entities[0], Numeric(scale=0)), **kwargs)
        return original_query(*entities, **kwargs)

    monkeypatch.setattr(db, "query", postgres_query)
    product = db.query(Product).first()
    cart = client.post("/cart", headers=auth_headers, json={"product_id": product.id}).json()
    checkout, _, product_id = jewellery(
        client,
        auth_headers,
        db,
        items=[
            dict(
                product_id=str(product.id),
                backend_product_id=product.id,
                cart_item_id=str(cart["id"]),
                qty=1,
            )
        ],
    )
    payment_id = provider.capture(checkout["order_id"])
    proof = dict(
        razorpay_order_id=checkout["order_id"],
        razorpay_payment_id=payment_id,
        razorpay_signature="0" * 64,
    )
    if entry == "verify":
        result = client.post("/payments/razorpay/verify", headers=auth_headers, json=proof)
    else:
        result = client.post(
            "/payments/razorpay/webhook",
            headers={"x-razorpay-signature": "synthetic", "x-razorpay-event-id": "evt_numeric"},
            content=json.dumps(
                dict(
                    event="payment.captured",
                    payload=dict(
                        payment=dict(entity=dict(id=payment_id, order_id=checkout["order_id"]))
                    ),
                )
            ),
        )
    assert result.status_code == 200, result.text
    assert decimal_queries
    local = db.get(OrderSnapshot, checkout["local_order_id"])
    audit = json.loads(local.raw_payload)["razorpay_finalization"]
    assert type(audit["referral_rewards_awarded"]) is int
    assert audit["referral_rewards_awarded"] == 0
    assert local.payment_status == "verified"
    assert db.get(Product, product_id).stock_quantity == 9
    assert client.get("/cart", headers=auth_headers).json() == []
    points = db.get(RewardAccount, verified_user.id).balance_points
    entries = db.query(RewardEntry).count()
    assert points == 10

    replay = client.post("/payments/razorpay/verify", headers=auth_headers, json=proof)
    assert replay.status_code == 200, replay.text
    assert replay.json()["verified"] is True
    assert db.get(Product, product_id).stock_quantity == 9
    assert db.get(RewardAccount, verified_user.id).balance_points == points
    assert db.query(RewardEntry).count() == entries
    assert db.query(OrderSnapshot).filter_by(order_reference=checkout["order_id"]).count() == 1
