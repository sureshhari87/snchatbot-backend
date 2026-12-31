"""Synthetic server-clock admission checks; no provider or hosted requests."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import event

import checkout_availability as availability
import custom_design_api
import custom_design_balance
import custom_design_payments
import financial_checkout
import main
import savings_api
import savings_checkout
import voucher_funding


@pytest.fixture(autouse=True)
def clean_policy(monkeypatch):
    monkeypatch.delenv("CHECKOUT_COVERED_HOURS_ENABLED", raising=False)
    monkeypatch.delenv("CHECKOUT_COVERED_HOURS_PAUSED", raising=False)


def at(monkeypatch, utc):
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_ENABLED", "1")
    monkeypatch.setattr(availability, "_utc_now", lambda: datetime.fromisoformat(utc))


def test_default_off_does_not_read_clock_or_apply_pause(monkeypatch):
    clock = Mock(side_effect=AssertionError("Disabled policy must not read the clock"))
    monkeypatch.setattr(availability, "_utc_now", clock)
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_PAUSED", "1")
    availability.require_checkout_open()
    clock.assert_not_called()


@pytest.mark.parametrize("value", ["0", "false", "no", "off"])
def test_explicit_disabled_values(monkeypatch, value):
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_ENABLED", value)
    availability.require_checkout_open()


@pytest.mark.parametrize("value", ["1", "true", "yes", "on"])
def test_enabled_values_use_server_clock(monkeypatch, value):
    at(monkeypatch, "2027-01-04T07:00:00+00:00")
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_ENABLED", value)
    availability.require_checkout_open()


@pytest.mark.parametrize(
    ("utc", "open_now"),
    [
        ("2027-01-04T06:29:59.999999+00:00", False),
        ("2027-01-04T06:30:00+00:00", True),
        ("2027-01-04T08:29:59.999999+00:00", True),
        ("2027-01-04T08:30:00+00:00", False),
        ("2027-01-04T11:29:59.999999+00:00", False),
        ("2027-01-04T11:30:00+00:00", True),
        ("2027-01-04T15:29:59.999999+00:00", True),
        ("2027-01-04T15:30:00+00:00", False),
        ("2027-01-08T15:29:59+00:00", True),
        ("2027-01-09T07:00:00+00:00", False),
        ("2027-01-09T12:00:00+00:00", False),
        ("2027-01-10T07:00:00+00:00", False),
        ("2027-01-10T12:00:00+00:00", False),
        ("2027-01-03T18:30:00+00:00", False),
        ("2027-01-04T12:00:00+05:30", True),
        ("2027-01-04T02:30:00-04:00", True),
    ],
)
def test_ist_weekday_and_half_open_boundaries(monkeypatch, utc, open_now):
    at(monkeypatch, utc)
    if open_now:
        availability.require_checkout_open()
    else:
        with pytest.raises(HTTPException) as error:
            availability.require_checkout_open()
        assert error.value.status_code == 409
        assert error.value.detail == availability.CLOSED_MESSAGE


def test_manual_absence_pause_blocks_an_open_window(monkeypatch):
    at(monkeypatch, "2027-01-04T07:00:00+00:00")
    monkeypatch.setenv("CHECKOUT_COVERED_HOURS_PAUSED", "1")
    with pytest.raises(HTTPException) as error:
        availability.require_checkout_open()
    assert error.value.status_code == 409
    assert error.value.detail == availability.PAUSED_MESSAGE


@pytest.mark.parametrize(
    "name", ["CHECKOUT_COVERED_HOURS_ENABLED", "CHECKOUT_COVERED_HOURS_PAUSED"]
)
@pytest.mark.parametrize("value", ["", "maybe", "2"])
def test_malformed_enabled_policy_fails_closed(monkeypatch, name, value):
    at(monkeypatch, "2027-01-04T07:00:00+00:00")
    monkeypatch.setenv(name, value)
    with pytest.raises(HTTPException) as error:
        availability.require_checkout_open()
    assert error.value.status_code == 503
    assert "configuration requires review" in error.value.detail


def test_naive_clock_is_not_interpreted_as_host_local_time(monkeypatch):
    at(monkeypatch, "2027-01-04T12:00:00")
    with pytest.raises(HTTPException) as error:
        availability.require_checkout_open()
    assert error.value.status_code == 503
    assert error.value.detail == "Checkout clock requires review"


@pytest.mark.parametrize(
    ("operation", "args"),
    [
        (main.create_razorpay_checkout_order, (None, None, None, None)),
        (financial_checkout.checkout, (None, None, None, None)),
        (custom_design_payments.checkout, (None, None, None, None)),
        (custom_design_balance.checkout, (None, None, None, None)),
        (voucher_funding.checkout, (None, None, None, None)),
        (savings_checkout.checkout, (None, None, None, None, None)),
    ],
)
def test_every_creation_service_rejects_before_touching_dependencies(monkeypatch, operation, args):
    at(monkeypatch, "2027-01-09T07:00:00+00:00")
    with pytest.raises(HTTPException) as error:
        operation(*args)
    assert error.value.status_code == 409
    assert error.value.detail == availability.CLOSED_MESSAGE


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/payments/razorpay/orders", {}),
        ("/payments/razorpay/orders", {"commerce_source": "fastapi"}),
        ("/vouchers/1/checkout", None),
        ("/custom-designs/1/checkout", None),
        ("/custom-designs/1/balance/checkout", None),
        ("/savings/payments/1/checkout", None),
    ],
)
def test_authenticated_checkout_denial_has_no_dml_provider_or_alert(
    client, auth_headers, db, monkeypatch, path, body
):
    at(monkeypatch, "2027-01-09T07:00:00+00:00")
    for module in (financial_checkout, custom_design_api, custom_design_balance, savings_api):
        monkeypatch.setattr(module, "ENABLED", True)
    monkeypatch.setattr(custom_design_balance, "ONLINE", True)
    monkeypatch.setattr(main, "razorpay_checkout_is_configured", lambda: True)
    provider = Mock(side_effect=AssertionError("Closed checkout cannot contact a provider"))
    alert = Mock()
    monkeypatch.setattr(main, "call_razorpay", provider)
    monkeypatch.setattr(main, "send_monitoring_alert", alert)
    writes = []

    def observe(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            writes.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        response = client.post(path, json=body, headers=auth_headers)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == availability.CLOSED_MESSAGE
    assert response.json()["request_id"]
    assert writes == []
    provider.assert_not_called()
    alert.assert_not_called()


def test_closed_hours_do_not_replace_authentication(client, monkeypatch):
    at(monkeypatch, "2027-01-09T07:00:00+00:00")
    response = client.post("/payments/razorpay/orders", json={})
    assert response.status_code == 401


def test_client_clock_and_enable_fields_cannot_override_policy(client, auth_headers, monkeypatch):
    at(monkeypatch, "2027-01-09T07:00:00+00:00")
    response = client.post(
        "/payments/razorpay/orders",
        headers=auth_headers
        | {"X-Checkout-Open": "true", "X-Client-Time": "2027-01-04T12:30:00+05:30"},
        json={"checkout_enabled": True, "checkout_time": "2027-01-04T12:30:00+05:30"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == availability.CLOSED_MESSAGE


def test_enabled_clock_uses_aware_utc():
    assert availability._utc_now().utcoffset() == timezone.utc.utcoffset(None)
