"""Read-only provider evidence for legacy checkout refunds."""

from fastapi import HTTPException

import financial_provider as reads

REFUND_EVENTS = {"refund.created", "refund.processed", "refund.failed"}
PROCESSED = {"partially_refunded", "refunded"}


def require(condition, message="Refund evidence differs; reconciliation required"):
    if not condition:
        raise HTTPException(503, message)


def reconcile(provider, order, event_name, refund, payment_id, expected_paise, currency):
    refund_id = refund.get("id")
    require(event_name in REFUND_EVENTS)
    require(reads.identifier(refund_id, "rfnd") and reads.identifier(payment_id, "pay"))
    require(refund.get("payment_id") == payment_id == order.payment_reference)
    require(reads.identifier(order.order_reference, "order"))
    require(type(expected_paise) is int and expected_paise > 0 and currency == "INR")
    payment = reads.get(provider, "payments/" + payment_id)
    require(
        payment.get("entity") == "payment"
        and payment.get("id") == payment_id
        and payment.get("order_id") == order.order_reference
        and payment.get("currency") == currency
        and type(payment.get("amount")) is int
        and payment["amount"] == expected_paise
        and payment.get("status") in {"captured", "refunded"}
        and payment.get("captured") is True
        and type(payment.get("amount_refunded")) is int
        and 0 <= payment["amount_refunded"] <= expected_paise
    )
    refunds = reads.collection(provider, "payments/" + payment_id + "/refunds")
    seen = set()
    processed = {}
    current = None
    for item in refunds:
        item_id = item.get("id")
        amount = item.get("amount")
        require(
            item.get("entity") == "refund"
            and reads.identifier(item_id, "rfnd")
            and item_id not in seen
            and item.get("payment_id") == payment_id
            and item.get("currency") == currency
            and type(amount) is int
            and 0 < amount <= expected_paise
            and item.get("status") in {"processed", "pending", "failed"}
        )
        seen.add(item_id)
        if item_id == refund_id:
            current = item
        if item["status"] == "processed":
            processed[item_id] = amount
    require(current is not None)
    require(
        type(refund.get("amount")) is int
        and refund["amount"] == current["amount"]
        and refund.get("currency") == currency
    )
    if event_name == "refund.processed":
        require(current["status"] == "processed")
    total = sum(processed.values())
    require(total <= payment["amount_refunded"] <= expected_paise)
    if total == expected_paise:
        require(payment.get("refund_status") == "full")
        status = "refunded"
    elif total:
        status = "partially_refunded"
    else:
        require(current["status"] != "processed")
        status = "refund_pending" if current["status"] == "pending" else "refund_failed"
    return status, {
        "payment_id": payment_id,
        "refund_id": refund_id,
        "processed_refunds": processed,
        "processed_paise": total,
        "payment_paise": expected_paise,
        "provider_amount_refunded_paise": payment["amount_refunded"],
        "currency": currency,
    }
